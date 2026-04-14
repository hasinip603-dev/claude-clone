document.addEventListener('DOMContentLoaded', () => {
    const textarea = document.getElementById('search-input');
    const sendBtn = document.getElementById('send-btn');
    const chatHistory = document.getElementById('chat-history');
    const searchContainer = document.querySelector('.search-container');
    const mainContainer = document.querySelector('.center-container');
    const newThreadBtn = document.querySelector('.new-thread-btn');

    // --- Session / Locker Memory System ---
    let sessionId = null;
    
    // --- Robust Backend URL Detection ---
    // 1. If we're served via http/https (e.g. from Flask), use relative path ('' is best).
    // 2. If we're opened via file://, fallback to absolute 127.0.0.1:5000.
    const getBaseUrl = () => {
        if (window.location.protocol.startsWith('http')) {
            return ''; // Use relative path when served by the backend
        }
        return 'http://127.0.0.1:5000'; // Default fallback for local files
    };

    const BASE_URL = getBaseUrl();

    let isOffline = false;

    async function checkBackendStatus() {
        const statusDot = document.getElementById('backend-status');
        const statusText = document.getElementById('status-text');
        
        try {
            const controller = new AbortController();
            const timeoutId = setTimeout(() => controller.abort(), 3000); // 3s timeout
            
            const res = await fetch(`${BASE_URL}/api/health`, { signal: controller.signal });
            clearTimeout(timeoutId);
            
            if (res.ok) {
                if (statusDot) statusDot.classList.add('online');
                if (statusText) statusText.textContent = 'Backend: Online';
                isOffline = false;
            } else {
                throw new Error();
            }
        } catch (e) {
            if (statusDot) statusDot.classList.remove('online');
            if (statusText) statusText.textContent = 'Backend: Offline (Waiting for app.py...)';
            isOffline = true;
            console.warn('Backend connection failed. Is app.py running?');
        }
    }

    async function initSession() {
        try {
            const res = await fetch(`${BASE_URL}/api/session/new`, { method: 'POST' });
            const data = await res.json();
            sessionId = data.session_id;
            console.log('🔒 New memory locker:', sessionId);
            checkBackendStatus();
        } catch (e) {
            // Fallback to a local ID if backend is down
            sessionId = 'local-' + Date.now().toString(36);
            console.warn('Backend offline, using local session:', sessionId);
            checkBackendStatus();
        }
    }

    // Check status periodically
    setInterval(checkBackendStatus, 10000);

    // Start a session immediately
    initSession();

    // New Thread button resets everything
    if (newThreadBtn) {
        newThreadBtn.addEventListener('click', async () => {
            await initSession();
            chatHistory.innerHTML = '';
            mainContainer.classList.remove('has-chat');
            textarea.value = '';
            textarea.style.height = 'auto';
            hideDocBadge(); // Hide document badge on new thread
        });
    }

    // --- PDF Upload Logic ---
    const uploadBtn = document.getElementById('upload-btn');
    const fileInput = document.getElementById('pdf-file-input');
    const docBadge = document.getElementById('doc-badge');
    const docBadgeName = document.getElementById('doc-badge-name');
    const docUploadStatus = document.getElementById('doc-upload-status');
    const docClearBtn = document.getElementById('doc-clear-btn');

    if (uploadBtn && fileInput) {
        uploadBtn.addEventListener('click', () => fileInput.click());
        
        fileInput.addEventListener('change', async (e) => {
            const file = e.target.files[0];
            if (!file) return;

            if (!file.name.toLowerCase().endsWith('.pdf')) {
                alert('Please upload a PDF file.');
                return;
            }

            // Show badge with loading state
            showDocBadge(file.name, ' (Uploading...)');
            
            const formData = new FormData();
            formData.append('file', file);
            formData.append('session_id', sessionId);

            try {
                const res = await fetch(`${BASE_URL}/api/upload`, {
                    method: 'POST',
                    body: formData
                });
                const data = await res.json();
                
                if (data.success) {
                    showDocBadge(file.name, ' (Indexed)');
                    console.log('📄 PDF Indexed:', data);
                } else {
                    showDocBadge(file.name, ' (Error)');
                    alert('Upload failed: ' + data.error);
                }
            } catch (err) {
                showDocBadge(file.name, ' (Error)');
                console.error('Upload error:', err);
                alert('Connection error during upload.');
            }
        });
    }

    if (docClearBtn) {
        docClearBtn.addEventListener('click', async () => {
            try {
                await fetch(`${BASE_URL}/api/documents/clear`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ session_id: sessionId })
                });
                hideDocBadge();
                fileInput.value = ''; // Reset input
            } catch (err) {
                console.error('Clear error:', err);
            }
        });
    }

    function showDocBadge(name, status = '') {
        docBadge.style.display = 'flex';
        docBadgeName.textContent = name;
        docUploadStatus.textContent = status;
    }

    function hideDocBadge() {
        docBadge.style.display = 'none';
        docBadgeName.textContent = '';
        docUploadStatus.textContent = '';
    }

    textarea.focus();

    // Keyboard Shortcuts
    document.addEventListener('keydown', (e) => {
        // Ctrl + K for New Thread
        if (e.key === 'k' && (e.ctrlKey || e.metaKey)) {
            e.preventDefault();
            newThreadBtn.click();
        }
    });

    textarea.addEventListener('focus', () => {
        searchContainer.style.borderColor = 'var(--text-secondary)';
        searchContainer.style.boxShadow = '0 0 0 2px rgba(255, 255, 255, 0.05)';
    });

    textarea.addEventListener('blur', () => {
        searchContainer.style.borderColor = 'var(--border-color)';
        searchContainer.style.boxShadow = '0 4px 24px rgba(0, 0, 0, 0.4)';
    });

    textarea.addEventListener('input', () => {
        textarea.style.height = 'auto';
        textarea.style.height = (textarea.scrollHeight) + 'px';
    });

    // Handle Enter key
    textarea.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            handleSearch();
        }
    });

    sendBtn.addEventListener('click', handleSearch);

    async function handleSearch() {
        const message = textarea.value.trim();
        if (!message) return;

        // Transition to chat view if not already
        if (!mainContainer.classList.contains('has-chat')) {
            mainContainer.classList.add('has-chat');
        }

        // Add user message to UI
        addMessageToUI('user', message);
        textarea.value = '';
        textarea.style.height = 'auto';

        // Disable UI to prevent double-submissions
        sendBtn.disabled = true;
        textarea.disabled = true;
        searchContainer.style.opacity = '0.6';

        // Add loading state
        const loadingId = addLoadingIndicator(message);

        // ─── Cricket / IPL Fast-Track ───────────────────────
        const cricketKeywords = ['ipl', 'cricket', 'live score', 't20', 'test match', 'odi', 'csk', 'mi ', 'rcb', 'kkr', 'srh', 'dc ', 'rr ', 'pbks', 'gt ', 'lsg'];
        const isCricketQuery = cricketKeywords.some(k => message.toLowerCase().includes(k));
        
        if (isCricketQuery) {
            try {
                const teamQuery = message.toLowerCase().includes('ipl') ? 'IPL' : 
                                  message.toLowerCase().includes('test') ? 'Test' : 'cricket';
                const cricRes = await fetch(`${BASE_URL}/api/cricket/live?q=${encodeURIComponent(teamQuery)}`);
                const cricData = await cricRes.json();
                
                if (cricData.teams && cricData.teams.length >= 2) {
                    // Inject a sports card immediately before the AI answer
                    const fastCard = document.createElement('div');
                    fastCard.className = 'result-card sports-card';
                    const [t1, t2] = cricData.teams;
                    fastCard.innerHTML = `
                        <div class="sports-header">
                            <div class="live-indicator">
                                <span class="live-badge">${cricData.status?.toLowerCase().includes('live') ? 'LIVE' : 'MATCH'}</span>
                                <span class="match-info">${cricData.venue || ''}</span>
                            </div>
                            <span style="font-size:11px;color:var(--text-secondary)">${cricData.source || 'Live Data'}</span>
                        </div>
                        <div class="score-display">
                            <div class="team">
                                <div class="team-logo">${t1?.[0] || 'A'}</div>
                                <div class="team-name">${t1 || 'Team A'}</div>
                            </div>
                            <div style="text-align:center;flex:1">
                                <div class="score-num" style="font-size:18px;line-height:1.4">${cricData.score || 'VS'}</div>
                                <div style="font-size:11px;color:var(--text-secondary);margin-top:4px">${cricData.match || ''}</div>
                            </div>
                            <div class="team">
                                <div class="team-logo">${t2?.[0] || 'B'}</div>
                                <div class="team-name">${t2 || 'Team B'}</div>
                            </div>
                        </div>
                        <div style="font-size:12px;color:var(--text-secondary);margin-top:12px;text-align:center">${cricData.status || ''}</div>`;
                    chatHistory.appendChild(fastCard);
                    chatHistory.scrollTop = chatHistory.scrollHeight;
                }
            } catch (cricErr) {
                console.warn('[Cricket] Fast-track failed:', cricErr);
            }
        }
        // ─────────────────────────────────────────────────────

        try {
            const response = await fetch(`${BASE_URL}/api/chat`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ message: message, session_id: sessionId })
            });

            const data = await response.json();
            removeLoadingIndicator(loadingId);

            if (response.ok && data.response) {
                addMessageToUI('ai', data.response);
            } else if (response.status === 429) {
                addMessageToUI('ai', '⏳ **Rate limit reached.** Google allows limited messages per minute on the free tier. Please wait 60 seconds and try again.');
            } else {
                addMessageToUI('ai', '❌ Error: ' + (data.error || 'The server encountered an issue.'));
            }
        } catch (error) {
            removeLoadingIndicator(loadingId);
            addMessageToUI('ai', 'Error: Could not connect to backend. Make sure app.py is running.');
            console.error('Fetch error:', error);
        } finally {
            // Re-enable UI
            sendBtn.disabled = false;
            textarea.disabled = false;
            searchContainer.style.opacity = '1';
            textarea.focus();
        }
    }

    function addMessageToUI(role, text) {
        const messageDiv = document.createElement('div');
        messageDiv.className = `chat-message ${role}-message`;
        
        const header = document.createElement('div');
        header.className = 'message-header';
        
        if (role === 'user') {
            header.innerHTML = '<i data-lucide="user"></i> User';
        } else {
            header.innerHTML = '<i data-lucide="sparkles" style="color: var(--accent-teal)"></i> Perplexity Pro';
        }

        const content = document.createElement('div');
        content.className = 'message-content';
        
        if (role === 'ai') {
            // Check for special tags and render cards
            let processedText = text;
            
            // Sources Grid Detection (Pro Feature)
            if (text.includes(':::sources')) {
                processedText = processedText.replace(/:::sources([\s\S]*?):::/g, (match, p1) => {
                    const lines = p1.trim().split('\n').filter(l => l.trim());
                    let gridHtml = '<div class="sources-grid">';
                    lines.forEach((line, index) => {
                        const [title, url] = line.replace(/^\[\d+\]\s*/, '').split('|').map(s => s.trim());
                        const domain = url ? new URL(url).hostname : 'source';
                        const favicon = `https://www.google.com/s2/favicons?domain=${domain}&sz=64`;
                        gridHtml += `
                        <a href="${url}" target="_blank" class="source-item">
                            <div class="source-number">${index + 1}</div>
                            <img src="${favicon}" class="source-favicon" onerror="this.src='https://api.iconify.design/lucide:globe.svg'">
                            <div class="source-title">${title || domain}</div>
                        </a>`;
                    });
                    gridHtml += '</div>';
                    return gridHtml;
                });
            }

            // Citation Badge Rendering
            processedText = processedText.replace(/\[(\d+)\]/g, (match, p1) => {
                return `<a class="citation-badge" href="#source-${p1}">${p1}</a>`;
            });

            // Sports Score Detection
            if (text.includes(':::sports')) {
                processedText = text.replace(/:::sports([\s\S]*?):::/g, (match, p1) => {
                    const lines = p1.trim().split('\n');
                    const teams = lines[0].split('vs').map(t => t.trim());
                    const score = lines[1] || '0 - 0';
                    const status = lines[2] || 'Live';
                    return `
                    <div class="result-card sports-card">
                        <div class="sports-header">
                            <div class="live-indicator"><span class="live-badge">Live</span></div>
                            <div class="match-info">${status}</div>
                        </div>
                        <div class="score-display">
                            <div class="team">
                                <div class="team-logo">${teams[0]?.[0] || 'A'}</div>
                                <div class="team-name">${teams[0] || 'Team A'}</div>
                            </div>
                            <div class="score-num">${score}</div>
                            <div class="team">
                                <div class="team-logo">${teams[1]?.[0] || 'B'}</div>
                                <div class="team-name">${teams[1] || 'Team B'}</div>
                            </div>
                        </div>
                    </div>`;
                });
            }
            
            // News Detection
            if (text.includes(':::news')) {
                processedText = processedText.replace(/:::news([\s\S]*?):::/g, (match, p1) => {
                    const parts = p1.trim().split(/[||\n]/).map(s => s.trim()).filter(s => s);
                    const source = parts[0] || 'Top News';
                    const headline = parts[1] || 'Breaking Update';
                    const summary = parts.slice(2).join(' ') || '';
                    return `
                    <div class="result-card news-card">
                        <div class="news-meta">${source}</div>
                        <div class="news-headline">${headline}</div>
                        <div class="news-summary">${summary}</div>
                    </div>`;
                });
            }

            // Weather Detection
            if (text.includes(':::weather')) {
                processedText = processedText.replace(/:::weather([\s\S]*?):::/g, (match, p1) => {
                    const [temp, condition, loc] = p1.trim().split('|').map(s => s.trim());
                    return `
                    <div class="result-card weather-card">
                        <div class="weather-main">
                            <div class="temp-val">${temp || '--'}°</div>
                            <div class="weather-desc">
                                <div class="condition">${condition || 'Clear'}</div>
                                <div class="location">${loc || 'Unknown'}</div>
                            </div>
                        </div>
                        <i data-lucide="cloud-sun" style="width: 32px; height: 32px; color: #3b82f6;"></i>
                    </div>`;
                });
            }

            if (window.marked) {
                content.innerHTML = marked.parse(processedText);
            } else {
                content.textContent = processedText;
            }
        } else {
            content.textContent = text;
        }

        messageDiv.appendChild(header);
        messageDiv.appendChild(content);
        chatHistory.appendChild(messageDiv);
        
        // Refresh icons
        if (window.lucide) lucide.createIcons();
        
        // Scroll to bottom of the main content container
        const mainContent = document.querySelector('.main-content');
        if (mainContent) {
            mainContent.scrollTo({ top: mainContent.scrollHeight, behavior: 'smooth' });
        }
    }

    function addLoadingIndicator(userQuery = "") {
        const id = 'loading-' + Date.now();
        const loadingDiv = document.createElement('div');
        loadingDiv.id = id;
        loadingDiv.className = 'chat-message ai-message';
        
        const queryLower = userQuery.toLowerCase();
        let currentStatus = "Thinking...";
        if (queryLower.includes('score') || queryLower.includes('match')) currentStatus = "Fetching live scores...";
        else if (queryLower.includes('news') || queryLower.includes('headline')) currentStatus = "Getting latest headlines...";
        else if (queryLower.includes('weather')) currentStatus = "Checking current conditions...";
        else if (queryLower.includes('search')) currentStatus = "Searching the web...";
        else if (userQuery.length > 20) currentStatus = "Analyzing query...";

        loadingDiv.innerHTML = `
            <div class="message-header"><i data-lucide="sparkles"></i> Perplexity Pro</div>
            <div class="message-content">
                <div class="loading-container">
                    <div class="loading-status">
                        <div class="status-spinner"></div>
                        <span id="status-text-${id}">${currentStatus}</span>
                    </div>
                    <div class="pulse-bar"></div>
                </div>
            </div>
        `;
        chatHistory.appendChild(loadingDiv);
        
        // Cycle status messages for "Deep Research" feel
        let step = 0;
        const steps = [
            "Initiating Pro Research...",
            "Searching multiple databases...",
            "Scanning top 3 sources...",
            "Analyzing match statistics...",
            "Synthesizing final answer..."
        ];
        
        const interval = setInterval(() => {
            const statusEl = document.getElementById(`status-text-${id}`);
            if (statusEl && step < steps.length) {
                statusEl.innerText = steps[step++];
            } else {
                clearInterval(interval);
            }
        }, 3000);

        if (window.lucide) lucide.createIcons();
        return id;
    }

    function removeLoadingIndicator(id) {
        const el = document.getElementById(id);
        if (el) el.remove();
    }

    // --- Category Tabs Logic ---
    const tabs = document.querySelectorAll('.category-tab');
    const promptList = document.querySelector('.prompt-list');

    const promptsData = {
        'Navigate my taxes': [
            'Prepare my 2025 taxes for my review',
            'Review my prepared 2025 tax return for errors',
            'Calculate my 2025 self-employment tax and estimated payments',
            'Maximize my 2025 tax deductions as a small business owner'
        ],
        'Lead generation': [
            'Find potential B2B clients in the sustainability sector',
            'Draft a cold reach sequence for marketing agencies'
        ],
        'Organize my life': [
            'Create a 4-week fitness plan for beginners',
            'Draft a weekly meal prep schedule'
        ],
        'Create': [
            'Write a Python script to automate data scraping',
            'Design a landing page layout'
        ]
    };

    tabs.forEach(tab => {
        tab.addEventListener('click', () => {
            tabs.forEach(t => t.classList.remove('active'));
            tab.classList.add('active');

            const categoryText = tab.innerText.replace('New', '').trim();
            const prompts = promptsData[categoryText] || [];
            
            promptList.innerHTML = '';
            prompts.forEach(prompt => {
                const item = document.createElement('div');
                item.className = 'prompt-item';
                item.textContent = prompt;
                item.addEventListener('click', () => {
                    textarea.value = prompt;
                    handleSearch();
                });
                promptList.appendChild(item);
            });
        });
    });

    // Make initial prompt items clickable
    document.querySelectorAll('.prompt-item').forEach(item => {
        item.addEventListener('click', () => {
            textarea.value = item.textContent;
            handleSearch();
        });
    });

    // Sidebar items click to search
    document.querySelectorAll('.history-item').forEach(item => {
        item.addEventListener('click', () => {
            textarea.value = item.textContent;
            handleSearch();
        });
    });

    // --- Voice Input Logic ---
    const micBtn = document.getElementById('mic-btn');
    const voiceStatus = document.getElementById('voice-status');
    const statusText = voiceStatus.querySelector('.status-text');

    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

    if (SpeechRecognition) {
        const recognition = new SpeechRecognition();
        recognition.continuous = false;
        recognition.interimResults = true;
        recognition.lang = 'en-US';

        let isRecording = false;

        micBtn.addEventListener('click', () => {
            if (isRecording) {
                recognition.stop();
            } else {
                try {
                    recognition.start();
                } catch (e) {
                    console.error('Recognition already started', e);
                }
            }
        });

        recognition.onstart = () => {
            isRecording = true;
            micBtn.classList.add('active');
            voiceStatus.classList.add('active');
            statusText.textContent = 'Listening...';
        };

        recognition.onresult = (event) => {
            let interimTranscript = '';
            let finalTranscript = '';

            for (let i = event.resultIndex; i < event.results.length; ++i) {
                if (event.results[i].isFinal) {
                    finalTranscript += event.results[i][0].transcript;
                } else {
                    interimTranscript += event.results[i][0].transcript;
                }
            }

            if (finalTranscript) {
                textarea.value = finalTranscript;
                textarea.style.height = 'auto';
                textarea.style.height = (textarea.scrollHeight) + 'px';
            } else if (interimTranscript) {
                textarea.value = interimTranscript;
            }
        };

        recognition.onend = () => {
            isRecording = false;
            micBtn.classList.remove('active');
            voiceStatus.classList.remove('active');
            
            // Auto-send if there's content
            if (textarea.value.trim().length > 0) {
                handleSearch();
            }
        };

        recognition.onerror = (event) => {
            isRecording = false;
            micBtn.classList.remove('active');
            voiceStatus.classList.remove('active');
            
            if (event.error === 'no-speech') {
                alert('No voice detected. Please try again.');
            } else if (event.error === 'not-allowed') {
                alert('Microphone access denied. Please check your browser settings.');
            } else {
                console.error('Speech recognition error:', event.error);
            }
        };
    } else {
        micBtn.style.display = 'none';
        console.warn('Web Speech API is not supported in this browser.');
    }
});
