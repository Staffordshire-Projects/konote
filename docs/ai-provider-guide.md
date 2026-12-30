# AI Provider Guide

**For:** administrators and whoever looks after the server

KoNote works without AI. This guide says what each AI feature sends, where it goes, and how to turn it on.

## What AI does

| Feature | What is sent | Switch | Service |
|---|---|---|---|
| **Metric rationale:** a note on why a metric is worth tracking, in English and French | The metric's name, definition, category, type and scale | AI Tools (on) | OpenRouter |
| **Standard codes for programs and metrics:** suggests codes from a published list | Their names, descriptions and definitions | AI Tools (on) | OpenRouter |
| **Standard codes for goals** | Goal names, descriptions and the participant's own words, up to 10 goals at a time | AI on Participant Text (**off**) | Yours, in `INSIGHTS_API_BASE` |
| **Goal draft:** turns what a participant said into a measurable goal with metrics | The participant's words, program name, that person's plan section names, metric definitions | AI on Participant Text (**off**) | Yours, in `INSIGHTS_API_BASE` |
| **Feedback summary** in Outcome Insights | Up to 30 participant quotes with their goal names, existing theme names, program trends and counts | AI on Participant Text (**off**) | Yours, in `INSIGHTS_API_BASE` |
| **Ask a Question** on Suggestion Themes | The manager's question and up to 50 participant suggestions. If there are none, other participant quotes | AI on Participant Text (**off**) | Yours, in `INSIGHTS_API_BASE` |

"AI Tools" must be on for either group to work. Nothing is sent until a service is also set in `.env`.

A scale that AI drafted for one person's goal is never sent to OpenRouter.

French translation of the screens is separate. A developer runs `translate_strings`, which sends interface text only.

## What is removed, and what can remain

Before participant text is sent, KoNote removes the names of everyone ever enrolled in the program, staff names, email addresses, phone numbers, SINs, postal codes, dates and most street addresses.

**Other identifying details can remain:** a relative's name, a town, an employer, a health condition, or a story that people would recognise. Treat what is sent as personal information, and check with your privacy officer or board before you turn it on.

Also:

- Quotes are used only in programs with 15 or more active participants. Demo mode skips this check.
- Quotes from people a worker is blocked from are left out. Executives' summaries use suggestions only.
- The audit log records who used AI on participant text, when, for which program and which service. It does not record the text.
- Feedback summaries are not saved. Theme names and descriptions made from them are.

## Turn on metric rationales and codes for programs and metrics

1. Put `OPENROUTER_API_KEY` in `.env`. To change the model, set `OPENROUTER_MODEL`.
2. Run `docker compose up -d web`.

## Turn on AI for participant text

1. Choose a service that accepts OpenAI-style requests: your own server (for example Ollama) or a hosted one. Ask which country it is in, how long it keeps text, and whether it trains on it.
2. Put these in `.env`:

   ```bash
   INSIGHTS_API_BASE=https://llm.youragency.ca/v1
   INSIGHTS_API_KEY=your-key
   INSIGHTS_MODEL=the-model-name
   INSIGHTS_ALLOWED_HOSTS=llm.youragency.ca
   ```

3. Run `docker compose up -d web`.
4. Open **Admin > Settings > Features**. "Where AI text goes" shows the service KoNote will use. Check it.
5. Turn on **AI on Participant Text**.

The address must use `https`. Plain `http` works only for `localhost`, which in Docker means the KoNote container itself.

**There is no fallback.** If the service is missing, wrong or down, the feature shows an error and nothing is sent anywhere else. Standard codes are then suggested by matching words on your own server. To use OpenRouter for participant text, you must enter its address, `https://openrouter.ai/api/v1`, yourself.

For running your own model server, see the [design record](../tasks/design-rationale/self-hosted-llm-infrastructure.md).

## Turn it off

Turn off **AI on Participant Text**, or turn off **AI Tools** to stop everything. Goals, notes and themes already saved stay.

## If something does not work

| What you see | Check |
|---|---|
| No "Suggest a draft" or "Draft report summary" button | Both switches are on, and the Features page shows a usable service |
| An error after pressing the button | The service is running, and the key and model name are right. See `docker compose logs web` |
| "Participant-text AI is not usable" in the log | `INSIGHTS_API_BASE` is missing, does not use `https`, or is not in `INSIGHTS_ALLOWED_HOSTS` |
