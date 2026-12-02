def sub(p, a, b):
    s = open(p, encoding="utf-8", newline="").read()
    assert s.count(a) == 1, (p, s.count(a), a[:60])
    open(p, "w", encoding="utf-8", newline="").write(s.replace(a, b))


sub("app/services/outreach.py",
    r'''body = re.sub(r"[^.\n]*\{\{doc_links\}\}[^\n]*", "", body)''',
    r'''body = re.sub(r"[^.\n]*\{\{doc_links\}\}\.?[ \t]*", "", body)''')
sub("app/services/responses.py",
    r'''r"valid\w*|expedit\w*|by \d|by (?:the )?\d|before|no later|not later|minimum order|exclud\w*|not include\w*|excl\.|surcharge|"
                           r"escalat\w*|price (?:adjust|review)|cancel\w*|non[- ]refundable|retention|penalt\w*|liabilit\w*)\b", re.I)''',
    r'''r"valid\w*|expedit\w*|before|no later|not later|minimum order|exclud\w*|not include\w*|surcharge|"
                           r"escalat\w*|price (?:adjust|review)|cancel\w*|non[- ]refundable|retention|penalt\w*|liabilit\w*)\b|\bby\s+\d", re.I)''')
print("ok")
