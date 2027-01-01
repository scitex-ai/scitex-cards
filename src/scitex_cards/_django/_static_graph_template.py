"""Render the bundled graph even when the site's template loader fails."""

from pathlib import Path

from django.template import Context, Engine


def render_static_graph(mermaid_src, store, count, summary, internal_chrome):
    engine = Engine(
        dirs=[str(Path(__file__).with_name("templates"))],
        libraries={"static": "django.templatetags.static"},
    )
    template = engine.get_template("scitex_cards/_static_graph.html")
    return template.render(
        Context(
            {
                "mermaid_src": mermaid_src,
                "store": store,
                "count": count,
                "summary": summary,
                "internal_chrome": internal_chrome,
            }
        )
    )
