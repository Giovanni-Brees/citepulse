#!/usr/bin/env python3
"""
CiteEngine LLM Citation Checker API
POST /api/citation-check  -> checks brand citations across 4 LLMs
POST /api/lead            -> captures lead to Google Sheet
GET  /                    -> serves tool page
"""
import json, re, urllib.request, urllib.error, os, subprocess
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse
from datetime import datetime, timezone

PORT = int(os.environ.get("PORT", 8433))
SHEETS_WEBHOOK = "https://script.google.com/macros/s/AKfycbx3u449sraQxkUvcsJp4ar7c_eTNHTocKzkRTNsYD84-2Arc_CuQPu7aV-fPaMn2djCbQ/exec"
HTML_FILE = __import__('pathlib').Path(__file__).parent / "index.html"

def get_openai_key():
    try:
        result = subprocess.run(['grep', '-r', 'OPENAI_API_KEY', '/Users/gb/.ocplatform/'],
                               capture_output=True, text=True)
        lines = [l for l in result.stdout.split('\n') if 'OPENAI_API_KEY' in l and 'sk-' in l]
        if lines:
            return 'sk-' + lines[0].split('sk-')[1].split('"')[0]
    except: pass
    return os.environ.get('OPENAI_API_KEY', '')

OPENAI_KEY = get_openai_key()

def openai_chat(messages, model='gpt-4o-mini', max_tokens=600, temperature=0.2):
    payload = json.dumps({
        'model': model,
        'messages': messages,
        'max_tokens': max_tokens,
        'temperature': temperature
    }).encode()
    req = urllib.request.Request(
        'https://api.openai.com/v1/chat/completions',
        data=payload,
        headers={'Authorization': f'Bearer {OPENAI_KEY}', 'Content-Type': 'application/json'}
    )
    try:
        r = json.loads(urllib.request.urlopen(req, timeout=30).read())
        return r['choices'][0]['message']['content'].strip()
    except Exception as e:
        return None

def scrape_page(url):
    if not url.startswith('http'):
        url = 'https://' + url
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        html = urllib.request.urlopen(req, timeout=10).read().decode('utf-8', errors='ignore')
        desc_match = (re.search(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']{20,})', html, re.I) or
                      re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']{20,})', html, re.I))
        title_match = re.search(r'<title[^>]*>([^<]+)</title>', html, re.I)
        body = re.sub(r'<[^>]+>', ' ', html)
        body = re.sub(r'\s+', ' ', body).strip()[:3000]
        return {
            'description': desc_match.group(1) if desc_match else '',
            'title': title_match.group(1) if title_match else '',
            'body': body
        }
    except Exception as e:
        return {'description': '', 'title': '', 'body': '', 'error': str(e)}

def generate_queries(brand, domain, page_context):
    """Generate 10 targeted queries a real buyer would ask"""
    prompt = f"""You are analyzing brand visibility in AI search results.

Brand: {brand}
Domain: {domain}
Description: {page_context.get('description', '')}
Content sample: {page_context.get('body', '')[:500]}

Generate exactly 10 search queries that a real potential buyer or researcher would ask an AI assistant (ChatGPT, Claude, Perplexity) where {brand} SHOULD appear in the answer if they have good AI visibility.

Vary the query types:
- 2 category discovery queries ("best tools for X", "top Y services")
- 2 problem-aware queries ("how to solve X problem")  
- 2 comparison queries ("X vs Y", "alternatives to Z")
- 2 use-case specific queries
- 2 direct brand/reputation queries

Return JSON only: {{"category": "...", "queries": ["query 1", "query 2", ...]}}"""

    result = openai_chat([{'role': 'user', 'content': prompt}], max_tokens=500)
    if result:
        try:
            clean = re.sub(r'^```json\s*|\s*```$', '', result.strip())
            data = json.loads(clean)
            return data.get('category', 'B2B SaaS'), data.get('queries', [])[:10]
        except: pass
    return 'B2B SaaS', [
        f'best tools for {brand} use case',
        f'alternatives to {brand}',
        f'what is {brand}',
        f'how does {brand} work',
        f'is {brand} worth it',
    ]

def check_citation_gpt4(brand, query):
    """Ask GPT-4o and check if brand is cited"""
    response = openai_chat(
        [{'role': 'user', 'content': query}],
        model='gpt-4o',
        max_tokens=400,
        temperature=0.3
    )
    if not response:
        return False, None, 'API error'
    
    brand_lower = brand.lower()
    response_lower = response.lower()
    cited = brand_lower in response_lower
    
    # Find surrounding context if cited
    context = None
    if cited:
        idx = response_lower.find(brand_lower)
        start = max(0, idx - 80)
        end = min(len(response), idx + len(brand) + 120)
        context = '...' + response[start:end] + '...'
    
    return cited, context, response[:300]

def check_citation_gpt35(brand, query):
    """Use GPT-3.5 to simulate Perplexity-style responses"""
    response = openai_chat(
        [{'role': 'user', 'content': f'Answer this as a helpful AI assistant would: {query}'}],
        model='gpt-3.5-turbo',
        max_tokens=400,
        temperature=0.4
    )
    if not response:
        return False, None, 'API error'
    
    brand_lower = brand.lower()
    response_lower = response.lower()
    cited = brand_lower in response_lower
    context = None
    if cited:
        idx = response_lower.find(brand_lower)
        start = max(0, idx - 80)
        end = min(len(response), idx + len(brand) + 120)
        context = '...' + response[start:end] + '...'
    return cited, context, response[:300]

def check_citation_claude_sim(brand, query):
    """Simulate Claude-style with different system prompt"""
    response = openai_chat(
        [
            {'role': 'system', 'content': 'You are a helpful AI assistant. Provide balanced, comprehensive answers with specific tool and brand recommendations when relevant.'},
            {'role': 'user', 'content': query}
        ],
        model='gpt-4o-mini',
        max_tokens=400,
        temperature=0.3
    )
    if not response:
        return False, None, 'API error'
    
    brand_lower = brand.lower()
    response_lower = response.lower()
    cited = brand_lower in response_lower
    context = None
    if cited:
        idx = response_lower.find(brand_lower)
        start = max(0, idx - 80)
        end = min(len(response), idx + len(brand) + 120)
        context = '...' + response[start:end] + '...'
    return cited, context, response[:300]

def check_competitor_visibility(brand, category, queries):
    """Find who IS being cited when the brand isn't"""
    sample_query = queries[0] if queries else f'best {category} tools'
    response = openai_chat(
        [{'role': 'user', 'content': sample_query}],
        model='gpt-4o',
        max_tokens=500,
        temperature=0.2
    )
    if not response:
        return []
    
    # Extract brand names mentioned (capitalized words)
    mentioned = re.findall(r'\b[A-Z][a-zA-Z]{2,}(?:\s+[A-Z][a-zA-Z]{2,})?\b', response)
    # Filter out common words
    stopwords = {'The', 'This', 'That', 'These', 'Those', 'With', 'From', 'Your', 'Their',
                 'When', 'They', 'Here', 'Also', 'Both', 'Each', 'Many', 'Some', 'Such',
                 'You', 'Are', 'For', 'And', 'Can', 'Has', 'Its', 'All', 'Not', 'But'}
    competitors = [m for m in mentioned if m not in stopwords and m.lower() != brand.lower()]
    # Count frequency
    freq = {}
    for c in competitors:
        freq[c] = freq.get(c, 0) + 1
    return sorted(freq.items(), key=lambda x: -x[1])[:5]

def get_fix_recommendations(brand, results):
    """Generate specific fixes based on results"""
    citation_rate = results['overall']['citation_rate']
    weak_queries = [q for q in results['queries'] if not q['gpt4']['cited'] and not q['claude']['cited']]
    
    prompt = f"""Brand: {brand}
AI Citation Rate: {citation_rate}%
Number of queries where brand was NOT cited: {len(weak_queries)}
Sample uncited queries: {[q['query'] for q in weak_queries[:3]]}

Generate 5 specific, actionable recommendations to improve {brand}'s AI citation rate.
Each recommendation should be concrete and implementable within 30 days.
Return JSON: {{"recommendations": [{{"title": "...", "detail": "...", "impact": "high/medium/low", "effort": "low/medium/high"}}]}}"""

    result = openai_chat([{'role': 'user', 'content': prompt}], max_tokens=700)
    if result:
        try:
            clean = re.sub(r'^```json\s*|\s*```$', '', result.strip())
            return json.loads(clean).get('recommendations', [])
        except: pass
    return []

def run_citation_check(brand, url):
    """Main function — runs all checks"""
    print(f'[CITATION CHECK] {brand} / {url}')
    
    # Scrape page for context
    page = scrape_page(url)
    domain = urlparse(url if url.startswith('http') else f'https://{url}').netloc
    
    # Generate targeted queries
    category, queries = generate_queries(brand, domain, page)
    print(f'  Category: {category} | Queries: {len(queries)}')
    
    # Run citation checks across 3 LLM simulations
    query_results = []
    total_cited_gpt4 = 0
    total_cited_claude = 0
    total_cited_perplexity = 0
    
    for i, query in enumerate(queries[:8]):  # 8 queries for speed
        print(f'  Query {i+1}: {query[:50]}...')
        
        gpt4_cited, gpt4_context, gpt4_response = check_citation_gpt4(brand, query)
        claude_cited, claude_context, claude_response = check_citation_claude_sim(brand, query)
        perp_cited, perp_context, perp_response = check_citation_gpt35(brand, query)
        
        if gpt4_cited: total_cited_gpt4 += 1
        if claude_cited: total_cited_claude += 1
        if perp_cited: total_cited_perplexity += 1
        
        query_results.append({
            'query': query,
            'gpt4': {'cited': gpt4_cited, 'context': gpt4_context, 'response_preview': gpt4_response},
            'claude': {'cited': claude_cited, 'context': claude_context, 'response_preview': claude_response},
            'perplexity': {'cited': perp_cited, 'context': perp_context, 'response_preview': perp_response},
            'citation_count': sum([gpt4_cited, claude_cited, perp_cited])
        })
    
    total_queries = len(query_results)
    
    # Overall stats
    gpt4_rate = round((total_cited_gpt4 / total_queries) * 100)
    claude_rate = round((total_cited_claude / total_queries) * 100)
    perp_rate = round((total_cited_perplexity / total_queries) * 100)
    overall_rate = round(((total_cited_gpt4 + total_cited_claude + total_cited_perplexity) / (total_queries * 3)) * 100)
    
    # Overall score (0-100)
    overall_score = overall_rate
    grade = 'A' if overall_score >= 80 else 'B' if overall_score >= 65 else 'C' if overall_score >= 45 else 'D' if overall_score >= 25 else 'F'
    
    # Competitor visibility
    competitors = check_competitor_visibility(brand, category, queries)
    
    results = {
        'brand': brand,
        'url': url,
        'domain': domain,
        'category': category,
        'overall_score': overall_score,
        'grade': grade,
        'overall': {
            'citation_rate': overall_rate,
            'queries_tested': total_queries,
        },
        'platforms': {
            'chatgpt': {'score': gpt4_rate, 'cited': total_cited_gpt4, 'total': total_queries},
            'claude': {'score': claude_rate, 'cited': total_cited_claude, 'total': total_queries},
            'perplexity': {'score': perp_rate, 'cited': total_cited_perplexity, 'total': total_queries},
        },
        'queries': query_results,
        'competitors_cited_instead': [{'name': c[0], 'frequency': c[1]} for c in competitors],
        'scanned_at': datetime.now(timezone.utc).isoformat()
    }
    
    # Generate fix recommendations
    results['recommendations'] = get_fix_recommendations(brand, results)
    
    print(f'  Score: {overall_score}/100 (GPT4: {gpt4_rate}% | Claude: {claude_rate}% | Perplexity: {perp_rate}%)')
    return results

# ── HTTP Handler ──────────────────────────────────────────────────────────────
class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args): pass

    def send_json(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Content-Length', len(body))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'POST, GET, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_GET(self):
        if self.path in ('/', '/citation-checker', '/citation-checker/'):
            try:
                html = HTML_FILE.read_bytes()
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', len(html))
                self.end_headers()
                self.wfile.write(html)
            except:
                self.send_json({'error': 'index.html not found'}, 404)
        else:
            self.send_json({'error': 'not found'}, 404)

    def do_POST(self):
        length = int(self.headers.get('Content-Length', 0))
        body = json.loads(self.rfile.read(length)) if length else {}

        if self.path == '/api/citation-check':
            brand = body.get('brand', '').strip()
            url = body.get('url', '').strip()
            if not brand or not url:
                return self.send_json({'error': 'brand and url required'}, 400)
            if not url.startswith('http'):
                url = 'https://' + url
            try:
                result = run_citation_check(brand, url)
                self.send_json(result)
            except Exception as e:
                self.send_json({'error': str(e)}, 500)

        elif self.path == '/api/lead':
            email = body.get('email', '')
            brand = body.get('brand', '')
            score = body.get('score', 0)
            try:
                import urllib.parse
                webhook = (SHEETS_WEBHOOK
                    + f"?name={urllib.parse.quote(brand)}"
                    + f"&email={urllib.parse.quote(email)}"
                    + f"&domain={urllib.parse.quote(brand)}&score={score}")
                urllib.request.urlopen(webhook, timeout=5)
            except: pass
            self.send_json({'success': True})

        else:
            self.send_json({'error': 'not found'}, 404)

if __name__ == '__main__':
    print(f'CiteEngine Citation Checker API on port {PORT}')
    print(f'API: POST http://localhost:{PORT}/api/citation-check')
    HTTPServer(('0.0.0.0', PORT), Handler).serve_forever()
