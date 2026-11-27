import requests
try:
    r = requests.get('http://127.0.0.1:5001/static/projects.js', timeout=10)
    content = r.text
    lines = content.split('\n')
    for i, line in enumerate(lines):
        # Check for template literal issues
        if '\`' in line and line.count('\`') == 1:
            print(f'Line {i+1}: Unclosed template literal: {line.strip()[:100]}')
    print('Check complete')
except Exception as e:
    print('Error:', type(e).__name__, e)