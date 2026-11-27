import requests
try:
    r = requests.get('http://127.0.0.1:5001/static/projects.js', timeout=10)
    content = r.text
    lines = content.split('\n')
    for i, line in enumerate(lines):
        # Check for double quoted strings next to each other
        if '"' in line and '"' in line:
            # Count quotes
            if line.count('"') > 2 and ',' not in line and '+' not in line:
                # Potential issue
                print(f'Line {i+1}: {line.strip()[:100]}')
except Exception as e:
    print('Error:', type(e).__name__, e)