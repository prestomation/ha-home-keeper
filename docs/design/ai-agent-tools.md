---
title: AI agent tools
summary: The tools that let an AI agent read data and documents, and change tasks and steps.
implements:
  - custom_components/home_keeper/agent_tools.py
  - custom_components/home_keeper/llm.py
  - custom_components/home_keeper/document_search.py
  - custom_components/home_keeper/document_text.py
  - custom_components/home_keeper/pdf_text.py
related: [events-api, store, recurrence, architecture, documents-photos, task-steps]
source_hash: 33a27698c5c2
---

# AI agent tools

Home Assistant 2026.8 and later lets an integration add tools to the built-in tool set of an
AI agent. Home Keeper adds 8: `find_tasks`, `get_history`, `find_appliances`, `list_low_stock`,
`complete_task`, `check_step`, `create_task` and `search_documents`. An app over MCP also gets
`get_document_link`. Each name starts with `home_keeper__`.

## Goals

- **G1. No guess.** A write happens only if exactly 1 record fits. Else the tool asks.
- **G2. No setup.** An agent that controls devices gets the tools with the update. The Expose
  page of Home Assistant turns them off.
- **G3. Small replies.** A reply has the facts for an answer, in computed form, with a fixed
  limit on its size. A large home does not fill the context of the model.
- **G4. Private data stays.** Costs, serial numbers, persons and photos never go out. Text from
  a document and a link to it go out only if an admin turns it on.
- **G5. Usage only.** The tools do what each signed-in user can do in the panel.

## Non-goals

- Administration: appliances, parts, stock, profiles and settings. `IDEAS.md` has the plan.
- A tool set of its own. The built-in set then gives each tool a second time.
- Sensor tasks, fixed schedules and edits of a task. The panel has the forms for them.
- Answers in the language of the user. The model translates.

## Design

### The rules and the glue

`agent_tools.py` is pure. Each rule takes a `Home` (tasks, assets, the time, area names) and
gives a `Reply`: the data, and for a write the service data. `llm.py` declares the tools,
calls the rule, and calls the service of the same action with the context of the
request. So the service checks, the events and the user of the write are the same as for a
call by hand. A completion and a check have the origin `home_keeper_ai_agent`.

Home Assistant imports `llm.py` itself. An older version never does, so the file has no
version check. Home Assistant 2026.10 added `ToolResult` and `ToolAnnotations`. Without them,
a tool gives the plain dict that 2026.8 and 2026.9 expect.

### Who gets the tools

`async_get_tools` gives the tools only for the set `assist`, only while the entry is loaded,
and only if the to-do list is exposed to the assistant of the request. Home Assistant asks
again for each request, so a change on the Expose page applies at once.

### Match a name

`words` makes lowercase words with no accents. It keeps the marks of Japanese, Hindi and Thai,
because they make a different word, and drops the vowel points of Hebrew and Arabic. `has_all`
needs each word of the search in the name of the task or of its appliance. A word of a language
with no spaces, such as Chinese, matches inside a name.

- 1 match: the write happens.
- 2 or more matches: the reply has `ask_user` and up to 5 `choices` with their ids. This is
  also the result if the words are the full name of 1 of them.
- 1 longer name, and the words are the full name of a task that is done or disabled: it asks.
- No match: `near` finds names that share a word, and the tool asks. It never writes.

A new task asks if `similar` finds an active task: 1 name has all words of the other, or half
of all words are in both. A task of a different appliance and a completed one-off task do not
count.

### Steps

`find_tasks` gives the count of the checked steps, and for 1 match each step with its group.
`check_step` first looks for the words in the text of a step, so the name of a group finds only
the group. If nothing fits, it also looks in the name of the group and of the task. If the words
also fit a step of a different task, it asks. The rule runs `steps.check` on a copy to get the
counts for the reply, and the service does the write.

`complete_task` does not ask about open steps, as each other surface with no dialog
([task-steps](task-steps.md#done-with-open-steps)). An automation or a speaker can have nobody who
answers, and then the task stays due. The reply has `steps_open`, the count, and `open_steps`,
which the agent must tell the user. A second call gets them from the log. An undo puts the checks
back.

### When a request can write

`Gate.decide` runs the rule of a write tool, and gives a refusal in 2 cases:

- The request got a question. A model can answer its own question.
- The request has 5 writes. Words in a note can tell a model to complete each task.

The gate knows a request by its context id, and the next message of the user is a new request.
The gate is off over MCP. There, 1 endpoint makes a context for each call, and the older one (SSE)
has 1 context for the full connection, so a question would stop each later write.

An `asyncio.Lock` runs 1 write at a time. So 2 equal calls cannot both find that no task
exists. A completion less than 10 minutes after the last one gives `already_done`, except for
a usage task, where each use counts, and a task that is due again. This also finds a task that is
not open after the completion, such as a one-off task.

### Create a task

`due` makes a one-off task, at the set due time. `every` and `unit` make a floating task,
which is due now, as in the panel. A wrong date or a missing schedule is an error that the
model can correct in the same request.

### Documents

`search_documents` gives up to 4 passages of 1 appliance, with the document and the page.
`document_search.py` scores the words of each passage with BM25. A code such as `E 15` also
gives `e15`. It uses no AI model. A file with no text gives its name and the reason.

`document_text.py` reads a file at the first question, not at the upload: most files never get
a question. It starts `pdf_text.py` in a process of its own, 1 file at a time. That process sets
its limits on memory and CPU time, and a timeout kills it. A question waits 25 seconds, and the
reading goes on after that. The text goes beside the file as `<key>.text.json`, with the size and
the time of the file, so a new file is read again. It is not in the store and not in an export.
Only a fact about the file is saved. If the system stops the process, the next question tries again.

`get_document_link` signs the URL of the panel for 15 minutes. It gives the address that the app
uses now (`this_connection`) and the external address, because the app can download from a
different computer.

The option `ai_read_documents` is off at first and controls both tools, also over MCP. After a
passage goes out, `Gate` refuses each write of these tools in the same request. It cannot stop
other tools, such as `HassListCompleteItem` or a lock, so text in a PDF can still try to use them.
The panel shows the switch if Home Assistant has the `llm` component and the home has a PDF.

## Trade-offs

- **The built-in set** over **a set of its own**: no step for the user, but the tools are
  there for each agent that controls devices. The Expose page is the control.
- **A question for 2 matches** over **the best match**: 1 more sentence in the chat, but no
  completion of a wrong task.
- **pypdf** over **pypdfium2**: 2 times slower, but pure Python, so 1 small file works on each
  computer. pdfminer.six is 9 times slower.
- **Install pypdf at the first search** over **a requirement in the manifest**: a home with no
  internet access still loads Home Keeper after an update.
- **Complete and tell** over **a question about open steps**: the work of the user is recorded,
  but a user who forgot a step must undo the completion.
- **English errors** over **translated errors**: the model reads them, not the user.

## One-way doors

- The names and the input fields of the tools (`api_surface.AGENT_TOOLS`). The instructions
  of a user can name them. A reply can get new keys.
- The completion origin `home_keeper_ai_agent`.
- The option key `ai_read_documents`.
