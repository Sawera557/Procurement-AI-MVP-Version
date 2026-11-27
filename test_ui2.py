import requests
try:
    r = requests.get('http://127.0.0.1:5001/', timeout=30)
    if 'project-new-btn' in r.text:
        print('project-new-btn found in HTML')
    else:
        print('project-new-btn NOT found in HTML')
    if 'panel-projects' in r.text:
        print('panel-projects found')
    if 'data-view="projects"' in r.text:
        print('data-view=projects found')
    else:
        print('data-view=projects NOT found')
except Exception as e:
    print('Error:', type(e).__name__, e)