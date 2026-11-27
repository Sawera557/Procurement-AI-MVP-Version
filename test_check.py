import requests
try:
    r = requests.get('http://127.0.0.1:5001/', timeout=10)
    content = r.text
    if 'id="project-modal"' in content:
        print('project-modal found in initial HTML')
    else:
        print('project-modal NOT found in initial HTML')
    if 'project-modal' in content:
        print('project-modal mentioned in HTML')
    else:
        print('project-modal NOT mentioned in HTML')
except Exception as e:
    print('Error:', type(e).__name__, e)