# Notes are Markdown

You can use **Markdown** in the **Notes** field of a task, an appliance, a part, or a
completion. This helps with content such as numbered steps or a table of settings. Headings,
**bold** and *italic* text, lists, links, tables, quotes, and code all work, as in
GitHub-flavored Markdown.

You can write notes in 2 places:

- **On the page.** Select **Edit note** on the Notes card. Once your text has Markdown in it,
  a preview shows below the editor.
- **In the edit form** of a task, appliance, part, or completion, which has the same preview.

<img src="../../images/41-panel-note-editor-preview.png" alt="The inline note editor on a task detail page: a textarea containing Markdown, with a live preview below it rendering the heading and bullet list" width="820">

Home Keeper stores the Markdown text as you wrote it. The to-do item and calendar event
descriptions get the same text, and Home Assistant shows it with its own Markdown support.
Services and events also give you the text.

To set notes in an automation, use `home_keeper.add_task` or `home_keeper.update_task` for
a task, and `home_keeper.add_asset` or `home_keeper.update_asset` for an appliance and its
parts.

Notes are shown with Home Assistant's `ha-markdown` component, which removes unsafe content
and matches your theme.
