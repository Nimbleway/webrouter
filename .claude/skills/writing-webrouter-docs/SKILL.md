---
name: writing-webrouter-docs
description: Use when you write, edit or review a page under docs/ or an example README in the webrouter repository, or add a page to the Integrations tab.
---

# Writing WebRouter docs

A docs page has two readers. A person skims the headings and the first sentence under each. An agent
reads every word and acts on exact names, parameters and links. Write for both: the point first, the
exact names always.

## Before you write

Answer three questions in one line each. If one has no answer, ask before drafting.

- Kind: a guide walks one task from install to a working result. A reference lists every option
  with its default. A concept page explains how a part of WebRouter behaves.
- Reader: who opens this page, and what they already have (a key, a framework, an agent).
- Purpose: what the reader can do after the page that they could not do before.

Read two neighboring pages of the same kind and match their shape and terms.

## Prose rules

- Put the conclusion first: in the page, in each section, in each paragraph.
- Keep one claim per sentence. Aim for about 20 words; 35 is the limit.
- Use a period, colon, comma or parentheses where a dash would go. The page holds no em or en dash.
- Write WebRouter in prose. Code keeps its own spelling in backticks: `web_router`, `web-router-mcp`.
- Turn a dense paragraph into a one-sentence intro and a list. Ordered rules, such as a fallback
  order, are a numbered list.
- Use a subheading where a paragraph would start with a bold phrase. A heading names its content,
  in sentence case, and is not a question.
- Use one term per concept across the page and the pages it links to. If the code says `provider`
  and the prose says backend, say which is which once and hold to it.
- Give a procedure step one action, and end it with something the reader can check.
- Keep the names readers search for (a product, a framework, an SDK) in the title and headings.
- Give each fact one home. Link to the page that owns it; restate only what the reader needs to
  finish this task.
- Describe the product as it is now. Leave out how it got here: no "recently added", no phases,
  no issue numbers.

## Cost and credentials

State plainly, near the top of any page that makes a call:

- which calls work with no key, and which need one;
- who bills for a call (the backend, the model vendor), and that WebRouter runs in the reader's process;
- that a number is an estimate when it is one.

## Code snippets

- Each snippet matches a runnable file under `examples/` or is run as written before the PR. Paste
  from the file that ran, not from memory.
- A variable name never collides with a parameter of the API next to it. Name the list `web_tools`
  when the call beside it takes `tools=`.
- Show the install line the snippet needs, with the extras it uses.
- Use exact names: the import path, the class, the parameter, the environment variable.

## Check every claim

A page ships only claims you traced to their source. This step caught real errors that read as
correct.

1. List each factual claim on the page: a default, a limit, when a value is validated, which
   exception is raised, what a call costs, what a tool returns.
2. Open the code, test or upstream documentation that decides it, and compare.
3. For a claim you cannot trace, leave it out and tell the human what is missing. Do not round a
   guess into a sentence.
4. Run the page's own example end to end. A default that is too small for the example's own page
   only shows when you run it.

When you rewrite an existing page, the content stays identical unless you found an error. After the
rewrite, compare with the original: no fact, number, parameter or link added or dropped.

## Patterns to cut

These read as filler. Remove them, and keep the fact they were wrapped around.

- Openers and transitions that carry no content: "Moreover", "It is worth noting", "Let's".
- Inflated weight: "powerful", "seamless", "robust", "plays a key role".
- Three items in a row out of habit, when the code has two or four.
- Bold used for emphasis more than once in a section.
- A closing sentence that repeats the section.

Leave code, quoted text, tables and identifiers as they are.

## Add a page to the Integrations tab

An integration appears in three places that must agree: its page, the sidebar and the overview grid.

1. Pick the kind of page.
   - A guide, `docs/integrations/<name>.mdx`, when the setup is documented here.
   - A link page, `docs/integrations/links/<name>.mdx`, when it lives elsewhere (a package, an
     example README, a directory listing). Its whole content is frontmatter: `title`, `description`
     and `url`. The `description` is what `llms.txt` shows an agent, so say what the integration
     does with WebRouter and whether it needs a key, in the style of the guide descriptions.
2. Pick the group: Frameworks and SDKs, Models, Agents, Apps and no-code, or Listings.
3. Add the page path to that group in `docs/docs.json`.
4. Add an `IntegrationTile` to the same section of `docs/integrations/overview.mdx`, in the same
   position as in the sidebar. Its `href` is the guide's path, or the link page's `url`.
5. Reuse a `kind` label already on the overview (for example "Maintained package", "MCP setup",
   "Example", "MCP directory") when one fits.
6. Add the logo to `docs/logo/integrations/`, SVG when the owner publishes one. Take it from the
   owner's own brand kit. Set `bare` on the tile when the logo is already a filled square.
7. For a guide with a runnable example, add `examples/<name>/` with its README and a row in
   `examples/README.md`. The page's snippets come from that example, and the page links to it.
8. Add a screenshot of the tile to the PR, as
   [CONTRIBUTING.md](../../../CONTRIBUTING.md#screenshots-for-docs-changes) describes.

A guide opens with what the integration is, what it adds, and whether it needs a key. Then come
install, a first working call, and sections named for what the reader does next. The Haystack and
Hermes Agent guides show the shape.

## Before the PR

- [ ] `uv run python -m scripts.docs_prose <each page you changed>` prints nothing.
- [ ] Every claim is traced, and every snippet was run as written.
- [ ] `make docs-site`, then `npx --yes mint@<version> broken-links` in `build/docs-site/docs`, is
      clean. Use the version `make docs-preview` pins in the Makefile.
- [ ] The PR has the screenshots
      [CONTRIBUTING.md](../../../CONTRIBUTING.md#screenshots-for-docs-changes) calls for, if any.
- [ ] The PR has the `skip-changelog` label, unless users would notice the change.
