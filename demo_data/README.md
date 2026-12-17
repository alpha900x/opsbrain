# Demo data (synthetic)

Mirror of a small `Ops_SOPs` Drive folder for Northstar Logistics. Nothing here is real.

How to load it into Google Drive:
1. Create a folder `Ops_SOPs` and share it (Viewer) with the service account.
2. Recreate the same sub-folders (`_Archive`, `Manager_Only`).
3. `.md` files: create a Google Doc with the SAME title as the file name (without `.md`) and paste the text.
   Use the heading styles Heading 1 / Heading 2 for the `#` / `##` lines.
4. `.csv` files: File > Import into a new Google Sheet with the same title (one tab; add more tabs if you like).
5. The `_Archive`, `Manager_Only`, `[OLD]` and `DEPRECATED` items must stay unindexed: they test the exclusion rules.

`eval/questions.jsonl` is written against this data. Doc titles must match the file names or `expected_doc` checks fail.
