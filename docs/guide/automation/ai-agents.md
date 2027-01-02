# AI agents

If you use an AI agent in Home Assistant, it can answer questions about your maintenance,
complete a task or a step, and add a task for you. This needs Home Assistant 2026.8 or later, and an
AI agent that uses the **Assist** tools. In the settings of the agent, this is the option
that lets it control your devices.

The agent gets the Home Keeper tools when the Home Keeper to-do list is exposed to Assist.
Home Assistant exposes a to-do list by default, so in most homes you have nothing to set up.

For an answer, the tools send data to the AI service of your agent. This is the names of tasks,
appliances and areas, the steps of tasks, the notes of completions, and the parts, dates and note
of an appliance. See the [full list](#what-the-ai-service-gets), or
[turn the tools off](#turn-the-tools-off).

The chats on this page are examples. The words of your agent can be different.

## Ask about your home

You can ask the agent about tasks, history, appliances and parts, for example:

- When did we last change the water filter?
- What is due this week?
- What parts must I buy?
- When does the warranty of the dishwasher end?

![A chat with the agent about the last filter change and the tasks of this week](../../images/ai-agent-ask.png)

## AI document access

The agent can search the PDF files that you [added to an appliance](../appliances/appliances.md)
or to one of its parts. For example, you can ask what an error code means, or how to clean a
filter. The answer names the document and the page.

![The agent explains error E15 and how to clean the filter, each with the page of the manual](../../images/ai-agent-documents.png)

This is off at first, for 2 reasons:

- The text goes to the AI service of the agent.
- Text in a PDF can contain instructions to the agent. The agent can then try to use the other
  tools that you expose to it, such as lights or locks. Turn this on only if you trust your files.

An admin can turn it on. You see the switch after you upload the first PDF file:

1. Open the Home Keeper panel and go to **Settings → General**.
2. Turn on **AI document access**.

<img src="../../images/ai-agent-settings.png" alt="The General card of the Settings tab, with the switch AI document access" width="736">

The setting is for all agents, also for an app that you connect over MCP. It is for all documents,
so the agent can also find text in a receipt. It sends only the
passages that fit your question, up to 4 each time.

The first question about a document can take longer, because Home Keeper reads the file then. The
first question of all also installs the PDF reader, which needs access to the internet. The agent
cannot search a scan with no text, a picture, a PDF with a password or a link to a website. It
then tells you which document it could not read.

After the agent reads a document, the Home Keeper tools change nothing until your next message. An
app over MCP does not have this rule.

## Complete a task

Tell the agent what you did, and it marks the task as done now. You can add a note, such as
"I used the last filter from the box".

If more than 1 task fits your words, nothing changes until you choose:

![The agent finds 2 furnace filter tasks, asks which one is done, and completes the one in the attic](../../images/ai-agent-complete.png)

If the task has [steps](../tasks/task-steps.md), tell the agent which ones you did, for example
"I drained the garden hose". It checks off the step or the group of steps, and the task stays
open until you say that it is done. If you complete a task that has open steps, the agent
completes it at once and tells you which steps were open. To go back, delete the completion in
the history of the task, and the checks come back.

The agent can make up to 5 changes with the Home Keeper tools for 1 message from you. Then it must
tell you what it changed, and ask you if it must go on. Home Assistant also gives the agent its own
to-do tools, and these have no limit.

A task with **Require tag scan** still needs its tag. The agent cannot complete it.

## Add a task

Give the agent a name and a date, or a name and an interval:

- Add a task to clean the gutters on May 1.
- Add a task to wash the car every 2 weeks.

A repeated task is due today at first. After that, the interval starts at each completion. You
can also name an appliance or give a note. If a similar task exists, the agent asks you before
it adds a new one.

![On a phone, the agent adds a gutter task, and then finds that a water filter task exists](../../images/ai-agent-create-mobile.png)

To change or delete a task, or to change an appliance, use the
[Home Keeper panel](../start/panel.md).

## What the AI service gets

When the agent uses a Home Keeper tool, Home Assistant sends the answer of the tool to your AI
service. If your AI model runs at home, the data stays at home.

| Sent for your question | Never sent by these tools |
| --- | --- |
| Names, areas, steps, due dates and history dates of tasks | Costs |
| Completion notes, and the note of 1 appliance | Serial numbers |
| Name, brand, model and dates of appliances | Persons |
| Names, numbers, stock and last replacement dates of parts | Photos |
| Names of documents and passages from PDF files, if an admin turned this on | |

A note and a step go to the AI service as you wrote them, so keep a password or a door code out
of both.

## Turn the tools off

1. In Home Assistant, go to **Settings → Voice assistants → Expose**.
2. Select **Home Keeper Tasks**.
3. Turn off **Assist**.

![The Home Keeper Tasks dialog on the Expose page, with the Assist switch](../../images/ai-agent-expose.png)

This turns the tools off for each agent. The agent then also loses the to-do list itself.

## Who can use the tools

Each person who can talk to the agent can use all the tools, also with a voice speaker. An
admin account is not necessary, as for tasks in the panel. Each completion and each new task
shows in the [logbook](events.md#task-history-in-the-logbook) with the user, if Home
Assistant knows who spoke.

## Apps outside Home Assistant

The [Model Context Protocol Server](https://www.home-assistant.io/integrations/mcp_server/)
integration of Home Assistant gives the same tools to other AI apps. The Expose page controls
these too.

If **AI document access** is on, an app that can download files can also get a link to a document.
The link opens the file with no login for 15 minutes, so do not share the chat in that time. If the
app runs outside your home, it needs your external address. You set that in
**Settings → System → Network**.

In such an app, turn on the confirmation for tools that change data. Without it, the app can
complete or add a task before you answer a question, and the limit of 5 changes does not apply.
