---
title: SKUEL Values
updated: 2026-12-15
status: current
category: design-principles
tags: [values, design, principles, simplicity]
related: [README.md, LEVERAGE_MAINTAINED_SOFTWARE.md]
---

# SKUEL Values

> SKUEL is made possible by the technologies it is built on. Its work is to support
> them and to stay out of their way.

Values reflect the character of SKUEL, and it matters that SKUEL has character. They
are applied pragmatically, not idealistically: SKUEL has to work, and the values direct
how each change is made.

This page is a beginning. It gives direction and is not complete: the last section
names what is still to be written.

## The technologies

FastHTML, HTMX, Alpine.js, HTML, Tailwind CSS, Neo4j, Python.

What SKUEL is able to do is the work of these technologies. It is not the result of
ingenuity in SKUEL's own engineering. SKUEL is an environment in which they work well
together.

## The values

**Humility.** SKUEL does not take credit for what its technologies make possible, and
it does not try to improve on them.

**Listen to the library.** Each technology is used the way its authors intend it to be
used. Its documentation and its conventions direct how SKUEL is developed.

**Stay out of the way.** SKUEL lets each technology function as it is intended to
function. SKUEL's own code does not stand between a developer and the library.

**Support them working together.** The work that belongs to SKUEL is where the
technologies meet. SKUEL supports an environment in which they interact well.

**No undue complexity.** SKUEL adds no abstraction that is not necessary. Its code is
clean.

**Open source.** SKUEL is built on open-source technologies and honours them.

## Questions to ask before adding something

1. Does the library already do this?
2. Is this how the library is meant to be used, by its own documentation?
3. Does this stand between a developer and the library?
4. Would the code be clearer without it?

## How each technology is meant to be used

Each entry quotes the technology's own documentation, then says what that asks of
SKUEL. The quotes are the authority; the sentence after them is SKUEL's reading.

### Python

> "Simple is better than complex." "Flat is better than nested." "Readability counts."
> "If the implementation is hard to explain, it's a bad idea."
> — [PEP 20](https://peps.python.org/pep-0020/)

> "code is read much more often than it is written." — [PEP 8](https://peps.python.org/pep-0008/)

SKUEL's Python is written to be read. The simple form is chosen, and an implementation
that is hard to explain is a sign to change it.

### FastHTML

> "FastHTML apps are just Python code" and "FastHTML's functionality maps 1:1 directly
> to HTML and HTTP" — [FastHTML docs](https://www.fastht.ml/docs/)

> "The components are simple Python functions" — [About FastHTML](https://www.fastht.ml/about/)

A route is a Python function and a component is a Python function. SKUEL's web code
reads as the HTML and HTTP it produces.

### HTML

> "Elements, attributes, and attribute values in HTML are defined (by this
> specification) to have certain meanings" … "Because HTML conveys meaning, rather than
> presentation" — [HTML Standard § 3.2.1](https://html.spec.whatwg.org/multipage/dom.html#semantics-2)

An element is chosen for what it means. How it looks is Tailwind's work.

### HTMX

> "htmx is a library that allows you to access modern browser features directly from
> HTML, rather than using javascript." … "on the server side you typically respond
> with HTML, not JSON" — [htmx docs](https://htmx.org/docs/)

The server answers an htmx request with HTML. What an element does is declared in
attributes on that element.

### Alpine.js

> "Alpine is a rugged, minimal tool for composing behavior directly in your markup."
> — [alpinejs.dev](https://alpinejs.dev/)

> "Everything in Alpine starts with an `x-data` directive." — [Start Here](https://alpinejs.dev/start-here)

Alpine holds the small state that belongs to the elements on the page. It stays
minimal.

### Tailwind CSS

> "You style things with Tailwind by combining many single-purpose presentational
> classes (utility classes) directly in your markup"
> — [Styling with utility classes](https://tailwindcss.com/docs/styling-with-utility-classes)

> "Don't construct class names dynamically" … "make sure any class names you're using
> exist in full" — [Detecting classes in source files](https://tailwindcss.com/docs/detecting-classes-in-source-files)

Classes are written in full, in the markup. Styles are reused through a component,
which in SKUEL is a Python function.

### Neo4j

> "Neo4j uses a property graph database model." … "Relationships describe a connection
> between a source node and a target node."
> — [Graph database concepts](https://neo4j.com/docs/getting-started/appendix/graphdb-concepts/)

> "Understand the domain and define specific use cases (questions) for the application."
> — [Graph data modeling](https://neo4j.com/docs/getting-started/data-modeling/)

> "developers do not have to resort to string building to create a query."
> — [Cypher parameters](https://neo4j.com/docs/cypher-manual/current/syntax/parameters/)

A connection between two things is a relationship. The model is shaped by the
questions SKUEL asks of it, and a query takes its values as parameters.

## How these values are held to

These values are held by reading, asking and removing.

- **Read the library first.** A change to how SKUEL uses a technology starts from that
  technology's documentation.
- **Ask the four questions.** A change that adds an abstraction, a layer or a new kind
  of thing answers them where the change is proposed.
- **A layer says what it is for.** Code that sits over a core technology states, where
  it is defined, what the library does not do that it does. A layer that cannot say is
  removed.
- **Removal counts.** A change that leaves SKUEL smaller and still working honours
  these values as much as one that adds.
- **A check is machinery too.** A new lint rule, test or census written to hold a value
  is asked the same four questions.

## Values and principles

The [design principles](README.md) are how these values are practised. When a principle
and a value disagree, the value decides.

## Still to be written

- Where the other software SKUEL uses stands. It is listed in
  [Leverage Maintained Software](LEVERAGE_MAINTAINED_SOFTWARE.md).
- What open source asks of SKUEL beyond building on open-source technologies.
