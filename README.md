# Consensus

I built this Flask and D3 prototype to compare independent language-model responses and weighted votes in a live tree visualization.

[Open Consensus](https://dr.eamer.dev/consensus/).

## What it does

Each selected model receives the same question in a single round and returns a response with an AGREE, DISAGREE, or PARTIAL vote. Models do not exchange arguments, and the app does not implement a research or source-verification step.

Anthropic and Gemini carry more weight (they're royalty). OpenAI and xAI are lords. Mistral, Cohere, Groq, and Perplexity are knights. Each provider can run multiple sub-models, so the tree branches out to show their individual responses.

The tree lights up as each model responds. Green indicates agreement, red disagreement, and amber a partial vote or tie. Toggle providers on and off before each debate.

## The hierarchy

These are the configured models in `app.py`; availability depends on the provider library and API account.

| Rank | Provider | Weight per model | Models |
|------|----------|------------------|--------|
| Queen | Anthropic | 3× | Opus 4.7, Sonnet 4.6, Haiku 4.5 |
| King | Gemini | 3× | Flash 2.5, Flash 2.0 |
| Lord | OpenAI | 2× | GPT-4o, GPT-4o Mini |
| Lord | xAI | 2× | Grok 3 Mini |
| Knight | Mistral | 1× | Mistral Small |
| Knight | Cohere | 1× | Command R+ |
| Knight | Groq | 1× | Llama 3.3 70B, DeepSeek R1 |
| Knight | Perplexity | 1× | Sonar |

## Running the prototype

**Standalone installation is incomplete.** The required `llm_providers` package is not included in this repository or installed by `requirements.txt`. Installing the listed packages alone will not let `app.py` start. A public distribution of the provider library is still needed.

The following commands apply only if a compatible copy of that library is already available. The app requires Python 3.9 or later. The library must export `ProviderFactory.get_provider(name)` and `Message(role=..., content=...)`. Providers must support `complete(messages, model=...)`, returning text or an object with `.content`; optional `stream_complete(messages, model=...)` yields text chunks.

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
# Replace this placeholder with the directory containing llm_providers/.
export LLM_PROVIDERS_PATH=/path/to/provider-library-parent
```

Set the API keys for the providers to include, as required by the compatible provider library:

```bash
export ANTHROPIC_API_KEY=...
export GEMINI_API_KEY=...
export OPENAI_API_KEY=...
export XAI_API_KEY=...
export MISTRAL_API_KEY=...
export COHERE_API_KEY=...
export GROQ_API_KEY=...
export PERPLEXITY_API_KEY=...
python app.py
# http://localhost:5063
```

The launcher `bash start.sh` also starts the app and activates `venv` if present. `PORT` defaults to `5063`. Deselect providers without configured credentials. Press `Cmd+Enter` (or `Ctrl+Enter`) to start a debate.

I use `/api` routes on `localhost` and `127.0.0.1`, and `/consensus/api` on other hosts, with or without a trailing slash in the page URL. I can override the prefix with `<meta name="api-base" content="/your-prefix">` in `index.html` and route that prefix to Flask through a reverse proxy.

## Architecture

```
Browser → Flask (port 5063) → LLM providers (parallel threads)
                ↓
         SSE event stream → D3.js tree visualization
```

One Flask file, one HTML file. The backend queries selected models in parallel threads and streams events over SSE as each responds. The frontend renders a D3.js tree that updates in real time.

## How voting works

Each model receives the same system prompt asking for an assessment, confidence level, and vote with a one-sentence summary. Provider nodes show the most frequent valid sub-model stance. I see `TIE` for a provider tie; when no valid votes exist, the backend returns `UNCLEAR`, which the frontend displays as `PARTIAL`.

The final tally adds each model's vote with its provider's weight, rather than counting one vote per provider. An equal highest weighted total produces `TIE` with no winning stance. If every model errors or omits a valid vote, the result is `NO_QUORUM`. Otherwise, the displayed percentage is the winning stance's share of valid weighted votes, not a measure of factual accuracy.

## Current limits

- The provider library remains an external prerequisite, so a fresh clone is not a standalone installation.
- Responses are independent model outputs and are not verified research. Provider failures and unavailable models appear as errors.
- I configure up to 13 model tasks per debate through the unauthenticated endpoint; streaming attempts that fail before producing text or return no text can trigger additional completion fallback requests. A bundled limiter permits `DEBATE_RATE_LIMIT` starts per rolling minute (default `20`) and `MAX_CONCURRENT_DEBATES` active debates (default `2`). A rate of `0` blocks new debates; concurrency must be positive.
- These limits apply to one Python process. Public hosting needs authentication and shared admission limits at a gateway if multiple workers or instances are used.
- After the 180-second debate deadline, results include timeout errors. Running calls retain their concurrency slot until they finish, so hung calls can exhaust available slots. Python threads cannot cancel an in-progress provider call.
- Sessions and admission limits are held in memory. Restarting the process clears them. The frontend loads D3.js and Google Fonts from external services.

## Checks

The regression checks use Python's standard library and Node.js, with Flask and provider imports mocked. They cover voting, request validation, admission limits, timeout slot retention, tooltip text rendering, and API prefixes; they do not verify Flask HTTP integration or live provider calls.

```bash
python -m unittest discover -s tests -v
node --test tests/frontend.test.cjs
```

## License

[MIT](LICENSE).
