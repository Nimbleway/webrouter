"""The docs prose check: what it flags on a page, and what it leaves alone."""

from __future__ import annotations

from pathlib import Path

from scripts.docs_prose import main

LONG = " ".join(["word"] * 40) + "."

DRAFT = f"""---
title: "A page"
description: "Frontmatter is not prose — leave it."
---

```a one-line span is not an open code block```

Search works with no key — extract does too.

{LONG}

Install web-router first.

~~~md title="Using `uv`"
echo web-router
~~~
Install web-router here.
"""

FIXED = """---
title: "A page"
---

Search works with no key. Extract does too.

Install WebRouter first.
"""

CODE_ONLY = """Run `web-router-mcp` or read [the repo](https://example.com/web-router) at https://example.com/web-router.

```bash
pip install web-router  # a dash — in a comment
```

~~~sh
echo web-router
~~~

````md
```bash
pip install web-router
```
The web-router line above and this one are still inside the example.
````
"""


def test_a_draft_is_flagged_on_each_rule_and_the_fixed_page_passes(tmp_path: Path, capsys) -> None:
    draft, fixed = tmp_path / "draft.mdx", tmp_path / "fixed.mdx"
    draft.write_text(DRAFT, encoding="utf-8")
    fixed.write_text(FIXED, encoding="utf-8")

    assert main([str(draft)]) == 1
    report = capsys.readouterr().out
    assert "draft.mdx:8: em or en dash" in report
    assert "draft.mdx:10: sentence of 40 words" in report
    assert "draft.mdx:12: write WebRouter" in report
    assert "draft.mdx:17: write WebRouter" in report  # the line after a tilde fence, not the code inside it
    assert report.count("draft.mdx:") == 4

    assert main([str(fixed)]) == 0


def test_code_inline_code_and_link_targets_are_not_prose(tmp_path: Path) -> None:
    page = tmp_path / "page.mdx"
    page.write_text(CODE_ONLY, encoding="utf-8")
    assert main([str(page)]) == 0
