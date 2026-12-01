"""Tiny stdlib HTML->text converter used at image build time for the specs."""
import html.parser, re, sys
class P(html.parser.HTMLParser):
    BLOCK = {"p","div","br","tr","li","h1","h2","h3","h4","h5","h6","table","pre"}
    def __init__(self): super().__init__(); self.out=[]; self.skip=0
    def handle_starttag(self, t, a):
        if t in ("script","style"): self.skip+=1
        if t in self.BLOCK: self.out.append("\n")
        if t in ("td","th"): self.out.append(" | ")
    def handle_endtag(self, t):
        if t in ("script","style"): self.skip-=1
        if t in self.BLOCK: self.out.append("\n")
    def handle_data(self, d):
        if not self.skip: self.out.append(d)
p=P(); p.feed(open(sys.argv[1], encoding="utf-8", errors="replace").read())
txt=re.sub(r"[ \t\r\f\v]+"," ","".join(p.out)); txt=re.sub(r"\n\s*\n+","\n\n",txt)
open(sys.argv[2],"w").write(txt.strip()+"\n")
