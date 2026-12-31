# Personal combined study book

The builder reads this repository's lessons and an authorized local inference
repository. It never fetches private content. The combined PDF and its source-hash
manifest belong in ignored `output/pdf/`, not this public Git repository.

From the scheduler root, install the pinned document-only dependencies into a
separate virtual environment, then run:

```powershell
python docs/tools/build_study_book.py --inference ../MLInferenceServer
python docs/tools/validate_study_book.py output/pdf/ml-systems-complete-study-guide.pdf
pdftoppm -r 100 -png output/pdf/ml-systems-complete-study-guide.pdf tmp/pdfs/page
```

Create `tmp/pdfs/` first. Use the document environment's Python executable if it
isn't activated. Poppler (`pdftoppm`) must be on PATH for rendering. Open the
rendered pages and inspect diagrams, code, tables and chapter transitions.

The renderer includes all Markdown files under both `docs/lessons` directories,
with explicit phase ordering and answers in a separate part. The fixed phase
ranges must be extended intentionally for later phases; coverage checks fail
if a newly added lesson isn't included. Two reference appendices are also included.
Markdown types it cannot render fail loudly. Diagram labels are rendered locally;
no private lesson is submitted to an external diagram service.

The validator checks every source paragraph, table-cell text and code block
against extracted PDF text, checks diagram labels, and scans glyph bounds. It
cannot replace visual inspection. The source manifest makes the exact included
files and their hashes reviewable without modifying the original study guides.
