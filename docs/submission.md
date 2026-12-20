# Submission evidence and remaining checks

## 1. Warm-up and time spent

Create the free OptiSigns trial at https://www.optisigns.com/ and try OptiBot. Record completion and actual focused hours; disclose work beyond the assignment's eight-hour timebox and what was cut. Current owner confirmation: warm-up not done; time not supplied.

## 2. AI Studio screenshot

1. Sign in at https://aistudio.google.com/ using the project/account that owns the API-indexed File Search store.
2. Use an AI Studio File Search-capable surface/demo. Connect the existing store named in local `data/state/file_search.json` (`store_name`); do not paste the entire checkpoint or upload the corpus by drag-and-drop. Python API upload is already implemented and verified.
3. Configure the system instruction exactly as below, also defined in `src/ai_integration/assistant.py`:

```text
You are OptiBot, the customer-support bot for OptiSigns.com.

• Tone: helpful, factual, concise.
• Only answer using the uploaded docs.
• Max 5 bullet points; else link to the doc.
• Cite up to 3 "Article URL:" lines per reply.
```

4. Ask exactly `How do I add a YouTube video?`. Check the answer against article 360051014713: Files/Assets → Apps → YouTube, enter name/URL, Save, then assign to a screen/playlist. The YouTube Dashboard article is a different feature.
5. Capture the real AI Studio page showing the question, complete response and cited support URL, with at most five bullets and three Article URL lines. Include the platform identity; hide keys/account details. The supplied `images/ai-studio-youtube.png` is now embedded in README: it shows the exact question, five answer bullets and the source article URL. The owner identifies it as AI Studio, but the image crops out the platform frame; existing-store connection and system instruction configuration still need independent verification.

AI Studio controls vary. If the available surface cannot connect an existing File Search store or set system instructions, this step is blocked: record the actual UI limitation rather than presenting ordinary chat or CLI as platform retrieval evidence. Do not fabricate or edit an answer into a screenshot. A platform configuration capture is useful alongside the answer screenshot.

Official references: [File Search guide](https://ai.google.dev/gemini-api/docs/file-search), [Google's AI Studio File Search demo announcement](https://blog.google/innovation-and-ai/technology/developers-tools/file-search-gemini-api/).

## 3. Exact embedded chunk count

The [Document resource](https://ai.google.dev/api/file-search/documents) lists document state and byte size but no total chunk count. `STATE_ACTIVE` verifies indexing, not an exact total. Retrieval grounding chunks count only query results. Do not treat either file count or a word-count estimate as total chunks embedded.

Current choice: retain the verified managed File Search implementation and disclose `provider_chunks=unknown`. AC4 remains incomplete. Resolving it with a different ingestion/vector backend would change the design and deployment; no such migration is included in P6.

## 4. Final check after adding evidence

Confirm README stays within roughly one rendered page, screenshot links render, no credentials appear, warm-up/time notes are accurate, and publish the evidence through a docs branch → dev → main. Existing successful cloud evidence: https://github.com/mmchouuu/docstream/actions/runs/50600175664 .
