"""Build the GitHub Pages site: namespace document with one anchor per term."""
import html, shutil, sys
from pathlib import Path
from rdflib import Graph, Namespace, RDF, RDFS, OWL, URIRef, Literal
from rdflib.namespace import DCTERMS

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site"
ENG = Namespace("https://kairose-master.github.io/engram-ontology/ns#")

g = Graph().parse(ROOT / "ontology" / "engram.ttl")

def en(s, p):
    vals = [o for o in g.objects(s, p) if isinstance(o, Literal)]
    for o in vals:
        if o.language in (None, "en"):
            return str(o)
    return str(vals[0]) if vals else ""

def short(u):
    u = str(u)
    for pre, ns in (("eng:", str(ENG)), ("prov:", "http://www.w3.org/ns/prov#"),
                    ("skos:", "http://www.w3.org/2004/02/skos/core#"), ("xsd:", "http://www.w3.org/2001/XMLSchema#"),
                    ("rdfs:", str(RDFS)), ("owl:", str(OWL))):
        if u.startswith(ns):
            name = u[len(ns):]
            return f'<a href="#{name}">{pre}{name}</a>' if pre == "eng:" else pre + name
    return html.escape(u)

def terms(kind):
    return sorted({s for s in g.subjects(RDF.type, kind) if isinstance(s, URIRef) and str(s).startswith(str(ENG)) and str(s) != str(ENG)}, key=str)

sections = [("Classes", OWL.Class), ("Object properties", OWL.ObjectProperty),
            ("Datatype properties", OWL.DatatypeProperty), ("Individuals", OWL.NamedIndividual)]
body, toc = [], []
for title, kind in sections:
    ts = terms(kind)
    if not ts:
        continue
    toc.append(f"<h3>{title}</h3><p>" + " · ".join(short(t) for t in ts) + "</p>")
    body.append(f"<h2>{title}</h2>")
    for t in ts:
        name = str(t)[len(str(ENG)):]
        rows = []
        for label, p in (("Subclass of", RDFS.subClassOf), ("Domain", RDFS.domain), ("Range", RDFS.range),
                         ("Subproperty of", RDFS.subPropertyOf), ("Type", RDF.type)):
            vals = [short(o) for o in g.objects(t, p) if isinstance(o, URIRef) and o != kind]
            if vals:
                rows.append(f"<tr><th>{label}</th><td>{', '.join(vals)}</td></tr>")
        body.append(f'<section id="{name}"><h3>{html.escape(en(t, RDFS.label) or name)} <code>eng:{name}</code></h3>'
                    f"<p>{html.escape(en(t, RDFS.comment))}</p><table>{''.join(rows)}</table></section>")

onto = URIRef(str(ENG))
css = ("body{font:16px/1.6 system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#222}"
       "code{background:#f3f3f3;padding:0 .3em}section{border-top:1px solid #ddd;padding:.5rem 0}"
       "th{text-align:left;padding-right:1rem;color:#555;font-weight:500}a{color:#0b57d0}")
def page(title, inner):
    return f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">' \
           f"<title>{html.escape(title)}</title><style>{css}</style><body>{inner}</body></html>"

title = en(onto, DCTERMS.title)
ns_inner = (f"<h1>{html.escape(title)}</h1><p>{html.escape(en(onto, DCTERMS.description))}</p>"
            f"<p>Namespace <code>{ENG}</code> · version {en(onto, OWL.versionInfo)} · "
            'license <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a> · '
            'source <a href="https://github.com/Kairose-master/engram-ontology">GitHub</a></p>'
            '<p>Machine-readable: <a href="../ns.ttl">ns.ttl</a> (Turtle) · '
            '<a href="../shapes/engram.shacl.ttl">SHACL shapes</a> · examples '
            '<a href="../examples/coding-agent.ttl">coding agent</a>, <a href="../examples/support-agent.ttl">support agent</a></p>'
            + "".join(toc) + "".join(body))

if OUT.exists():
    shutil.rmtree(OUT)
(OUT / "ns").mkdir(parents=True)
(OUT / "ns" / "index.html").write_text(page(title, ns_inner), encoding="utf-8")
(OUT / "index.html").write_text(page(title, f'<meta http-equiv="refresh" content="0; url=ns/"><p><a href="ns/">{html.escape(title)}</a></p>'), encoding="utf-8")
shutil.copy(ROOT / "ontology" / "engram.ttl", OUT / "ns.ttl")
for d in ("ontology", "shapes", "examples"):
    shutil.copytree(ROOT / d, OUT / d)
(OUT / ".nojekyll").write_text("")
print(f"built {OUT} with {sum(len(terms(k)) for _, k in sections)} terms")
