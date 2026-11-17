import re, sys
raw = open(sys.argv[1], encoding='utf-8').read()
body = raw.split('Markdown Content:',1)[1]
# drop page header/footer markers like "98AI 使用指南  AI 使用指南" / "11 10 AI 使用指南  AI 使用指南"
body = re.sub(r'\s*\d+(?: \d+)? ?AI +使用指南(?: +AI +使用指南)?[ \t]*', '\n', body)
CJK = r'[　-〿一-鿿＀-￯“”‘’、（）《》★☆•]'
lines = body.split('\n')
out = ''
for ln in lines:
    s = ln.strip()
    if not s:
        continue
    if out and not out.endswith('\n'):
        a, b = out[-1], s[0]
        if s.startswith('#') or s.startswith('•') or s.startswith('- ') or re.match(r'^(\d+(\.\d+)*\.? )', s) or re.match(r'^(充分|鼓励|适度|谨慎|限制|禁止)使用（', s):
            out += '\n'
        elif re.match(CJK, a) and re.match(CJK, b):
            pass
        else:
            out += ' '
    out += s
    if s.startswith('#'):
        out += '\n'
# whitespace cleanup: spaces between CJK chars / around CJK punctuation
for _ in range(2):
    out = re.sub(r'(?<=[一-鿿，。；：、（）“”]) +(?=[一-鿿，。；：、（）“”])', '', out)
    out = re.sub(r' +(?=[，。；：、）])', '', out)
    out = re.sub(r'(?<=[（“]) +', '', out)
out = re.sub(r' {2,}', ' ', out)
print(out)
