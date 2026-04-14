import os
import uuid
import threading
import webbrowser
import asyncio
import re
import io
import copy
import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from dotenv import load_dotenv
import requests
from bs4 import BeautifulSoup
from duckduckgo_search import DDGS
import PyPDF2
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
import numpy as np

CRAWL_READY = True # Always True for BS4

# Ensure the new SDK is imported
from google import genai
from google.genai.errors import APIError

# Load environment logic, override any parent OS env variables
load_dotenv(override=True)

app = Flask(__name__, static_folder='.', static_url_path='')
CORS(app)

# ─────────────────────────────────────────────────────────
# SDK Configuration
# ─────────────────────────────────────────────────────────
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
CRICAPI_KEY = os.getenv("CRICAPI_KEY", "")

NEWS_API_KEY = os.getenv("NEWS_API_KEY", "YOUR_NEWS_API_KEY")
CRIC_API_KEY = os.getenv("CRIC_API_KEY", "YOUR_CRIC_API_KEY")

# Initialize client if key is present
client = None
if GEMINI_API_KEY:
    try:
        client = genai.Client(api_key=GEMINI_API_KEY)
    except Exception as e:
        print(f"Warning: Failed to initialize genai.Client: {e}")

# Model Priority List
MODELS = [
    "gemini-2.0-flash-lite",
    "gemini-2.0-flash",
    "gemini-1.5-flash",
    "gemini-1.5-pro",
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemma-3-4b-it",
    "gemma-3-1b-it"
]

# Session memory store
memory_lockers = {}

# PDF / RAG document store
# Format: { session_id: { "filename": str, "chunks": [str], "vectorizer": TfidfVectorizer, "matrix": ndarray } }
pdf_store = {}

def get_or_create_locker(session_id):
    if session_id not in memory_lockers:
        memory_lockers[session_id] = {
            "created": datetime.utcnow().isoformat(),
            "history": []
        }
    return memory_lockers[session_id]

# ─────────────────────────────────────────────────────────
# RAG Functions
# ─────────────────────────────────────────────────────────
def extract_text_from_pdf(file_bytes: bytes) -> str:
    """Extract all text from a PDF using PyPDF2."""
    try:
        reader = PyPDF2.PdfReader(io.BytesIO(file_bytes))
        pages = []
        for page in reader.pages:
            text = page.extract_text()
            if text:
                pages.append(text.strip())
        return "\n\n".join(pages)
    except Exception as e:
        raise ValueError(f"Failed to read PDF: {str(e)}")

def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> list:
    """Split text into overlapping chunks of ~chunk_size words."""
    words = text.split()
    chunks = []
    i = 0
    while i < len(words):
        chunk = " ".join(words[i:i + chunk_size])
        chunks.append(chunk)
        i += chunk_size - overlap
    return chunks

def build_rag_index(session_id: str, filename: str, text: str):
    """Build TF-IDF index for RAG retrieval."""
    chunks = chunk_text(text)
    vectorizer = TfidfVectorizer(stop_words='english')
    matrix = vectorizer.fit_transform(chunks)
    pdf_store[session_id] = {
        "filename": filename,
        "chunks": chunks,
        "vectorizer": vectorizer,
        "matrix": matrix,
        "total_pages": text.count("\n\n") + 1
    }
    print(f"[RAG] Indexed {len(chunks)} chunks for session {session_id}", flush=True)
    return len(chunks)

def retrieve_relevant_chunks(query: str, session_id: str, top_k: int = 3) -> str:
    """Retrieve top_k most relevant chunks from the uploaded PDF using TF-IDF cosine similarity."""
    if session_id not in pdf_store:
        return ""
    store = pdf_store[session_id]
    try:
        query_vec = store["vectorizer"].transform([query])
        scores = cosine_similarity(query_vec, store["matrix"]).flatten()
        top_indices = np.argsort(scores)[::-1][:top_k]
        top_chunks = [store["chunks"][i] for i in top_indices if scores[i] > 0.01]
        if not top_chunks:
            return ""
        return "\n\n---\n\n".join(top_chunks)
    except Exception as e:
        print(f"[RAG] Retrieval error: {e}", flush=True)
        return ""

# ─────────────────────────────────────────────────────────
# Agentic Tools
# ─────────────────────────────────────────────────────────
def get_current_time() -> str:
    """Useful for getting the current date and time."""
    now = datetime.now()
    return now.strftime("Current Date: %Y-%m-%d\nCurrent Time: %H:%M:%S\nDay: %A")

def get_weather(location: str) -> str:
    """Useful for getting current weather information for a specific location."""
    if not CRAWL_READY:
        return "Weather tool not available."
    try:
        print(f"[WEATHER] Fetching weather for: {location}", flush=True)
        query = f"current weather in {location}"
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=3))
        if not results:
            return "Could not find weather data."
        
        info = f"Weather in {location}:\n"
        for r in results:
            info += f"- {r.get('body', '')}\n"
        return info
    except Exception as e:
        return f"Weather error: {str(e)}"

def get_sports_scores(match_description: str) -> str:
    """Useful for getting LIVE scores and match updates for any sport (cricket, football, etc)."""
    try:
        print(f"[SPORTS] Fetching scores for: {match_description}", flush=True)
        query = f"live score matches {match_description}"
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=5))
        if not results:
            return "No match data found."
        
        formatted = "Sports Results:\n"
        for r in results:
            formatted += f"- {r.get('title', '')}: {r.get('body', '')}\n"
        return formatted
    except Exception as e:
        return f"Sports error: {str(e)}"

def get_live_cricket(query: str = "IPL") -> str:
    """Fetches LIVE cricket match scores, specifically IPL or any other series. Uses CricAPI with Web Scraping fallback."""
    print(f"[CRICKET] Fetching live cricket: {query}", flush=True)
    
    # Primary: CricAPI
    if CRICAPI_KEY and CRICAPI_KEY != "your_cricapi_key_here":
        try:
            res = requests.get(
                f"https://api.cricapi.com/v1/currentMatches?apikey={CRICAPI_KEY}&offset=0",
                timeout=8
            )
            data = res.json()
            
            if data.get("status") == "success" and data.get("data"):
                matches = data["data"]
                keyword = query.lower()
                filtered = [m for m in matches if 
                    keyword in m.get("name", "").lower() or 
                    keyword in m.get("matchType", "").lower() or
                    any(keyword in t.lower() for t in m.get("teams", []))
                ] or matches
                
                if filtered:
                    match = filtered[0]
                    teams = match.get("teams", ["Team A", "Team B"])
                    score_data = match.get("score", [])
                    scores = []
                    for innings in score_data:
                        scores.append(f"{innings.get('inning','')}: {innings.get('r',0)}/{innings.get('w',0)} in {innings.get('o',0)} overs")
                    
                    result = (
                        f"Match: {match.get('name', 'Unknown')}\n"
                        f"Teams: {' vs '.join(teams)}\n"
                        f"Status: {match.get('status', 'Unknown')}\n"
                        f"Score: {' | '.join(scores) if scores else 'Not started'}\n"
                        f"Venue: {match.get('venue', 'Unknown')}\n"
                        f"Date: {match.get('dateTimeGMT', '')}"
                    )
                    return result
        except Exception as e:
            print(f"[CRICKET] CricAPI failed: {e}", flush=True)
    
    # Advanced Fallback: Scrape a news/score site via DuckDuckGo
    try:
        print("[CRICKET] Searching for live scores via Web...", flush=True)
        q = f"{query} live cricket score today"
        with DDGS() as ddgs:
            results = list(ddgs.text(q, max_results=3))
        
        if not results:
            return "No live cricket data found."
            
        # Try to scrape the first relevant-looking URL for better data
        best_url = results[0].get('href', '')
        if best_url:
            scraped_content = scrape_page(best_url)
            # Basic extraction from scraped text (looking for score-like patterns)
            # Find lines with numbers like "150/3" or "20 overs"
            lines = scraped_content.split('\n')
            scores_found = [l for l in lines if re.search(r'\d+/\d+', l) or re.search(r'\d+\s+overs', l)]
            
            if scores_found:
                formatted = f"Match: {query} Update\n"
                formatted += f"Source: {best_url}\n"
                formatted += f"Latest Info: {scores_found[0]}\n"
                if len(scores_found) > 1:
                    formatted += f"Details: {scores_found[1]}\n"
                return formatted

        # Fallback to snippets if scraping is thin
        formatted = f"Live Cricket ({query}) Search Updates:\n"
        for r in results[:2]:
            formatted += f"- {r.get('title', '')}: {r.get('body', '')}\n"
        return formatted
    except Exception as e:
        return f"Cricket fallback error: {str(e)}"

def get_latest_news(topic: str) -> str:
    """Useful for getting the absolute latest news headlines about a topic."""
    if not CRAWL_READY:
        return "News tool not available."
    try:
        print(f"[NEWS] Fetching news for: {topic}", flush=True)
        query = f"latest news {topic}"
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=5))
        if not results:
            return "No news found."
        
        formatted = "Latest News:\n"
        for r in results:
            formatted += f"- {r.get('title', '')}: {r.get('body', '')} (Source: {r.get('href', '')})\n"
        return formatted
    except Exception as e:
        return f"News error: {str(e)}"

def search_web(query: str) -> str:
    """General web search for facts, history, or detailed information. Returns citations."""
    if not CRAWL_READY:
        return "Search tool not available."
    try:
        print(f"[SEARCH] Pro Agent searching: {query}", flush=True)
        with DDGS() as ddgs:
            results = list(ddgs.text(query, max_results=6))
        if not results:
            return "No search results found."
        
        formatted = "Search Results and Sources:\n"
        for i, r in enumerate(results, 1):
            formatted += f"[{i}] {r.get('title', 'No Title')} ({r.get('href', '')}): {r.get('body', '')}\n"
        return formatted
    except Exception as e:
        return f"Search error: {str(e)}"

# ─────────────────────────────────────────────────────────
# Scraping Helper
# ─────────────────────────────────────────────────────────
def scrape_page(url: str) -> str:
    """Helper to scrape a URL using BeautifulSoup and requests."""
    try:
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept-Language': 'en-US,en;q=0.9',
        }
        print(f"[SCRAPER] Fetching: {url}", flush=True)
        response = requests.get(url, headers=headers, timeout=12)
        response.raise_for_status()
        
        # Use lxml if available, otherwise html.parser
        parser = 'html.parser'
        try:
            import lxml
            parser = 'lxml'
        except ImportError:
            pass

        soup = BeautifulSoup(response.text, parser)
        
        # Clean up unwanted elements
        for element in soup(['script', 'style', 'nav', 'footer', 'header', 'aside', 'form', 'iframe', 'noscript']):
            element.decompose()
            
        # Try to find main content areas
        content_selectors = [
            'main', 'article', '.main-content', '#main-content', '.post-content', 
            '.article-body', '.entry-content', 'div[role="main"]'
        ]
        
        main_content = None
        for selector in content_selectors:
            main_content = soup.select_one(selector)
            if main_content:
                break
        
        # If no specific container, try to find the largest text block
        if not main_content:
            main_content = soup.find('div', class_=re.compile(r'content|main|article', re.I))
        
        if main_content:
            text = main_content.get_text(separator='\n', strip=True)
        else:
            text = soup.get_text(separator='\n', strip=True)
            
        # Refine text: remove excessive newlines and whitespace
        lines = (line.strip() for line in text.splitlines())
        chunks = (phrase.strip() for line in lines for phrase in line.split("  "))
        clean_text = '\n'.join(chunk for chunk in chunks if chunk)
        
        # Return first 6000 chars of cleaned text (slightly more than before for better context)
        return clean_text[:6000]
    except Exception as e:
        print(f"[SCRAPER] Error for {url}: {e}", flush=True)
        return f"Scrape error for {url}: {str(e)}"

# ─────────────────────────────────────────────────────────
# Agentic Tools
# ─────────────────────────────────────────────────────────

async def deep_research(query: str) -> str:
    """Performs deep research by searching and then EXHAUSTIVELY scraping the top 3 most relevant websites using BeautifulSoup."""
    try:
        print(f"[DEEP RESEARCH] Initiating BS4 study of: {query}", flush=True)
        with DDGS() as ddgs:
            search_results = list(ddgs.text(query, max_results=3))
        
        if not search_results:
            return "No results to research deeply."

        urls = [r.get('href') for r in search_results if r.get('href')]
        print(f"[DEEP RESEARCH] Scraping {len(urls)} primary sources in parallel...", flush=True)
        
        # Use ThreadPoolExecutor for blocking requests.get in an async environment
        # Increased timeout and improved result aggregation
        with ThreadPoolExecutor(max_workers=3) as executor:
            # Wrap in try-except to prevent whole tool failure if one scrape hangs
            future_to_url = {executor.submit(scrape_page, url): url for url in urls}
            scrape_results = []
            for future in future_to_url:
                try:
                    result = future.result(timeout=15)
                    scrape_results.append(result)
                except Exception as exc:
                    scrape_results.append(f"Scrape failed for {future_to_url[future]}: {exc}")
            
        results_content = []
        for i, content in enumerate(scrape_results):
            url = urls[i] if i < len(urls) else "Unknown"
            title = search_results[i].get('title', 'Source') if i < len(search_results) else 'Source'
            results_content.append(f"[{i+1}] {title} ({url}):\n{content}")
        
        return "\n\n" + "="*40 + "\nRESEARCH RESULTS\n" + "="*40 + "\n\n" + "\n\n---\n\n".join(results_content)
    except Exception as e:
        return f"Deep Research error: {str(e)}"

def run_deep_research(query: str) -> str:
    """Logic to wrap the async deep_research tool."""
    return asyncio.run(deep_research(query))

def scrape_url(url: str) -> str:
    """Scrape a specific webpage URL for full content using BeautifulSoup."""
    return scrape_page(url)

# Alias for compatibility
def run_scrape(url: str) -> str:
    return scrape_url(url)

# Define tools for the SDK
TOOLS = [get_current_time, get_weather, get_live_cricket, get_sports_scores, get_latest_news, search_web, run_scrape, run_deep_research]

# System Prompt to guide the agent
SYSTEM_INSTRUCTION = """You are 'Perplexity Pro', a state-of-the-art Agentic AI.
Your goal is to provide extremely accurate, source-cited, real-time information.

CORE RULES:
1. CITATIONS: In your final answer, ALWAYS use [1], [2], etc. to cite facts based on the search/research results provided.
2. DOCUMENT CONTEXT: If a 'DOCUMENT CONTEXT' is provided, it is your PRIMARY source. Use it to answer the question accurately. If the document doesn't contain the answer but the query is general, you may supplement with web tools, but ALWAYS PRIORITIZE the document.
3. RESEARCH: For complex queries involving multiple domains, prefer the 'run_deep_research' tool.
4. CRICKET/IPL: For any cricket or IPL queries, ALWAYS call 'get_live_cricket' FIRST.
5. NO GIVING UP: Never say you cannot provide information if a tool is available.
6. STRUCTURED DATA: Use the specialized card syntax for scores, news, and weather.

CRITICAL UI FORMATS:
- SOURCES: At the end of EVERY response that uses tools or document context:
:::sources
[1] Source Title | https://url.com
:::

- SPORTS CARD: :::sports ... :::
- NEWS: :::news ... :::
- WEATHER: :::weather ... :::

7. Be concise but data-rich. Always prioritize live/provided context over internal knowledge."""

# ─────────────────────────────────────────────────────────
# Routes
# ─────────────────────────────────────────────────────────

@app.route('/')
def serve_index():
    return send_from_directory('.', 'index.html')

@app.route('/rag')
def serve_rag():
    """Serve the dedicated PDF RAG upload page."""
    return send_from_directory('.', 'rag.html')

# 🧠 MAIN AI ENDPOINT (Fallback/Direct API)
@app.route("/api/ask", methods=["POST"])
def ask_ai():
    try:
        user_input = request.json.get("question", "").lower()

        # 📰 NEWS (MAIN FEATURE)
        if "news" in user_input or "war" in user_input:
            url = f"https://newsapi.org/v2/everything?q={user_input}&language=en&apiKey={NEWS_API_KEY}"
            res = requests.get(url)
            data = res.json()

            articles = data.get("articles", [])[:5]

            if not articles:
                return jsonify({"answer": "No news found."})

            answer = "📰 Here are latest updates:\n"
            for a in articles:
                answer += f"- {a['title']}\n"

            return jsonify({"answer": answer})

        # 🏏 IPL (NO API → SIMULATED)
        elif "ipl" in user_input:
            return jsonify({
                "answer": "🏏 IPL data requires a cricket API key. Please add CricAPI to enable live scores."
            })

        # 🤖 GENERAL AI (BASIC RESPONSE)
        else:
            return jsonify({
                "answer": f"I understand your question: '{user_input}'. "
                          f"For full AI answers, connect an AI API."
            })

    except Exception as e:
        return jsonify({"error": "Something went wrong"}), 500

@app.route('/api/cricket/live', methods=['GET'])
def cricket_live():
    """Dedicated endpoint for live cricket/IPL data — called directly by the frontend."""
    query = request.args.get('q', 'IPL')
    result = get_live_cricket(query)
    
    # Parse structured result for card rendering
    lines = result.strip().split('\n')
    parsed = {}
    for line in lines:
        if ':' in line:
            key, _, val = line.partition(':')
            parsed[key.strip().lower()] = val.strip()
    
    teams = parsed.get('teams', '').split(' vs ') if 'teams' in parsed else []
    return jsonify({
        'raw': result,
        'match': parsed.get('match', ''),
        'teams': teams,
        'score': parsed.get('score', ''),
        'status': parsed.get('status', ''),
        'venue': parsed.get('venue', ''),
        'date': parsed.get('date', ''),
        'source': 'CricAPI' if (CRICAPI_KEY and CRICAPI_KEY != 'your_cricapi_key_here') else 'Web Search'
    })

@app.route('/api/upload', methods=['POST'])
def upload_document():
    """Upload a PDF document and build RAG index for the session."""
    if 'file' not in request.files:
        return jsonify({'error': 'No file provided'}), 400
    
    file = request.files['file']
    session_id = request.form.get('session_id', 'default')
    
    if file.filename == '':
        return jsonify({'error': 'No file selected'}), 400
    
    if not file.filename.lower().endswith('.pdf'):
        return jsonify({'error': 'Only PDF files are supported'}), 400
    
    try:
        file_bytes = file.read()
        filename = file.filename
        
        print(f"[RAG] Processing upload: {filename} ({len(file_bytes)} bytes) for session {session_id}", flush=True)
        
        # Extract text via PyPDF2
        text = extract_text_from_pdf(file_bytes)
        
        if not text.strip():
            return jsonify({'error': 'PDF appears to be empty or image-only (no extractable text)'}), 400
        
        # Build TF-IDF index
        num_chunks = build_rag_index(session_id, filename, text)
        word_count = len(text.split())
        
        return jsonify({
            'success': True,
            'filename': filename,
            'word_count': word_count,
            'chunks': num_chunks,
            'session_id': session_id,
            'message': f"'{filename}' indexed successfully ({word_count:,} words, {num_chunks} chunks). Ask me anything about it!"
        })
    
    except ValueError as e:
        return jsonify({'error': str(e)}), 422
    except Exception as e:
        print(f"[RAG] Upload error: {e}", flush=True)
        return jsonify({'error': f'Upload failed: {str(e)}'}), 500

@app.route('/api/documents', methods=['GET'])
def list_documents():
    """List uploaded documents for a session."""
    session_id = request.args.get('session_id', 'default')
    if session_id in pdf_store:
        store = pdf_store[session_id]
        return jsonify({
            'has_document': True,
            'filename': store['filename'],
            'chunks': len(store['chunks'])
        })
    return jsonify({'has_document': False})

@app.route('/api/documents/clear', methods=['POST'])
def clear_document():
    """Remove the uploaded document from a session."""
    session_id = request.json.get('session_id', 'default') if request.json else 'default'
    if session_id in pdf_store:
        del pdf_store[session_id]
        return jsonify({'success': True, 'message': 'Document cleared'})
    return jsonify({'success': False, 'message': 'No document to clear'})

@app.route('/api/rag-query', methods=['POST'])
def rag_query():
    """
    Dedicated RAG query endpoint for the PDF upload page.
    Retrieves relevant chunks from an uploaded PDF and uses Gemini (if available)
    to synthesize a grounded answer. Falls back to returning raw chunks if no AI key.
    """
    data = request.json or {}
    query = data.get('query', '').strip()
    session_id = data.get('session_id', 'default')

    if not query:
        return jsonify({'error': 'No query provided'}), 400

    if session_id not in pdf_store:
        return jsonify({'error': 'No document uploaded for this session. Please upload a PDF first.'}), 404

    # Retrieve relevant chunks
    chunks_text = retrieve_relevant_chunks(query, session_id, top_k=4)
    store = pdf_store[session_id]

    if not chunks_text:
        return jsonify({
            'answer': 'I could not find relevant content in the document for your query.',
            'chunks': [],
            'filename': store['filename'],
            'source': 'RAG (no match)'
        })

    # Try Gemini synthesis
    if client:
        try:
            prompt = (
                f"You are a helpful assistant that answers questions strictly based on the provided document context.\n\n"
                f"DOCUMENT: {store['filename']}\n\n"
                f"RELEVANT EXCERPTS:\n{chunks_text}\n\n"
                f"USER QUESTION: {query}\n\n"
                f"INSTRUCTIONS:\n"
                f"- Answer ONLY using the document excerpts above.\n"
                f"- If the answer is not in the excerpts, say 'This information is not found in the uploaded document.'\n"
                f"- Be concise and cite which part of the document you used.\n"
                f"- Format with markdown where helpful."
            )
            response = client.models.generate_content(
                model="gemini-2.0-flash-lite",
                contents=prompt
            )
            answer = response.text
            source = 'RAG + Gemini AI'
        except Exception as e:
            print(f"[RAG-QUERY] Gemini failed: {e}", flush=True)
            answer = f"**Relevant excerpts from '{store['filename']}':**\n\n{chunks_text}"
            source = 'RAG (raw chunks)'
    else:
        answer = f"**Relevant excerpts from '{store['filename']}':**\n\n{chunks_text}"
        source = 'RAG (raw chunks — no AI key)'

    # Return individual chunks for display
    raw_chunks = []
    if session_id in pdf_store:
        sv = pdf_store[session_id]["vectorizer"]
        sm = pdf_store[session_id]["matrix"]
        sc = pdf_store[session_id]["chunks"]
        try:
            from sklearn.metrics.pairwise import cosine_similarity as cs
            import numpy as np_local
            qv = sv.transform([query])
            scores = cs(qv, sm).flatten()
            top_idx = np_local.argsort(scores)[::-1][:4]
            raw_chunks = [
                {"text": sc[i], "score": round(float(scores[i]), 4)}
                for i in top_idx if scores[i] > 0.01
            ]
        except Exception:
            pass

    return jsonify({
        'answer': answer,
        'chunks': raw_chunks,
        'filename': store['filename'],
        'total_chunks': len(store['chunks']),
        'source': source
    })

@app.route('/api/health')
def health_check():
    return jsonify({
        'status': 'ok',
        'has_api_key': bool(client),
        'timestamp': datetime.utcnow().isoformat()
    })

@app.route('/api/session/new', methods=['POST'])
def new_session():
    session_id = str(uuid.uuid4())[:8]
    get_or_create_locker(session_id)
    return jsonify({'session_id': session_id})

@app.route('/api/chat', methods=['POST'])
def chat():
    if not client:
        return jsonify({'error': 'Backend is missing a valid API Key.'}), 400

    data = request.json or {}
    user_message = data.get('message', '')
    session_id = data.get('session_id', 'default')

    if not user_message:
        return jsonify({'error': 'No message provided'}), 400

    locker = get_or_create_locker(session_id)
    
    # RAG context injection: if user has uploaded a PDF, prepend relevant chunks
    rag_context = ""
    if session_id in pdf_store:
        rag_context = retrieve_relevant_chunks(user_message, session_id, top_k=3)
        if rag_context:
            filename = pdf_store[session_id]["filename"]
            print(f"[RAG] Injecting {len(rag_context.split())} words of PDF context from '{filename}'", flush=True)
    
    # If RAG context exists, inject it into the user message
    enriched_message = user_message
    if rag_context:
        enriched_message = (
            f"DOCUMENT CONTEXT (from uploaded file '{pdf_store[session_id]['filename']}'):\n"
            f"{rag_context}\n\n"
            f"USER QUESTION: {user_message}\n\n"
            f"INSTRUCTION: Answer using the document context above. If the answer isn't in the document, say so clearly."
        )

    locker["history"].append({
        "role": "user",
        "parts": [{"text": enriched_message}]
    })

    # Try models in priority order
    for model_name in MODELS:
        try:
            print(f"[CHAT] Attempting chat with model: {model_name}", flush=True)
            
            # Prepare config
            config = {
                "system_instruction": SYSTEM_INSTRUCTION,
                "tools": TOOLS,
                "automatic_function_calling": {"disable": False}
            }
            
            # Special case for Gemma (no tools support)
            if "gemma" in model_name:
                config.pop("tools", None)
                config.pop("automatic_function_calling", None)
                # If we are falling back to Gemma, let's try to give it some live context manually
                print(f"[FALLBACK] Injecting manual search context for {model_name}...", flush=True)
                
                manual_context = ""
                try:
                    search_results = search_web(user_message)
                    time_info = get_current_time()
                    manual_context = f"CONTEXT (Live Info):\n{time_info}\n{search_results}\n\n"
                except Exception as tool_err:
                    print(f"[ERROR] Manual tool fetch failed: {tool_err}", flush=True)
                
                enhanced_message = (
                    f"CONTEXT (Live Info):\n{manual_context}\n\n"
                    f"USER MESSAGE: {user_message}\n\n"
                    "INSTRUCTIONS:\n"
                    "1. Use [1], [2] citations in your text.\n"
                    "2. ALWAYS end with a :::sources block listing the titles and URLs found in the context.\n"
                    "Format:\n:::sources\n[1] Title | URL\n:::\n"
                    "3. If context is missing, say you'll search now (simulated fallback)."
                )
                
                response = client.models.generate_content(
                    model=model_name,
                    contents=enhanced_message
                )
            else:
                response = client.models.generate_content(
                    model=model_name,
                    contents=locker["history"],
                    config=config
                )
            
            generated_text = response.text
            print(f"[SUCCESS] Success with model: {model_name}", flush=True)
            
            # Append model response to history
            locker["history"].append({
                "role": "model",
                "parts": [{"text": generated_text}]
            })

            return jsonify({
                'response': generated_text,
                'model': model_name,
                'session_id': session_id,
                'memory_turns': len(locker["history"]) // 2
            })

        except Exception as e:
            err_str = str(e).lower()
            print(f"[ERROR] Model {model_name} failed: {e}", flush=True)
            
            if "503" in err_str or "429" in err_str or "quota" in err_str or "overloaded" in err_str:
                import time
                time.sleep(1) 
                continue
            else:
                continue

    # If all models fail
    locker["history"].pop() # Remove the user message since we couldn't answer
    return jsonify({'error': 'All integrated AI models are currently unavailable. Please try again in 30 seconds.'}), 503


def open_browser():
    webbrowser.open_new("http://127.0.0.1:5000")

if __name__ == '__main__':
    # You can comment out the threading timer if you don't want the browser to pop open repeatedly
    # threading.Timer(1.5, open_browser).start()
    app.run(host='0.0.0.0', port=5000, debug=True)
