# CLAUDE.md

## Project

Job Search Swarm: a coordinator agent plus specialist sub-agents (Scout, Evaluator, Sorter, Investigator, Writer, Critic) built on Claude Managed Agents. It finds job postings, scores them and prepares application files that the user reviews and sends. The system never sends anything itself.

## Language rule

All code in this repository is written in English:

- Identifiers (variables, functions, classes, files, modules)
- Comments and docstrings
- Error messages, log messages and CLI prompts
- Tests (names, comments, fixtures, sample data)
- Agent system prompts and skill files (`SKILL.md`)
- Commit messages and README content

Only the content produced for the end user at runtime (daily digest, cover letters, follow-up messages) may be in French, and that is controlled by the user's `languages` criterion, not hardcoded. Agent prompts must instruct the agent which language to answer in.

Do not mix languages inside a file. No accented characters in source code except inside runtime data for the end user.

## Privacy rules (non-negotiable)

- The CV and master CV live only in the encrypted local vault (`vault.py`). Never write their content to logs, error messages, temp files or git.
- Storing a CV requires a recorded consent (`Vault.record_consent`). Never bypass `consent_scope`.
- Anonymize the CV (name, email, phone, address) before sending anything to an API.
- Personal files are git-ignored: `.vault/`, `criteria.json`, `suivi.csv`, `outputs/`, `.env`, agent ID files. Never commit them.
- No tool for sending applications or clicking "Apply" is ever given to an agent.
- JobSpy (LinkedIn, Indeed) stays disabled unless the user explicitly accepts the warning.

## Commands

- Install: `uv sync`
- Tests: `uv run pytest`
- Python >= 3.13; use `uv add` for dependencies.

## Conventions

- Security guarantees (consent, vault access, deletion) are enforced in code, not in prompts.
- Deterministic work (CSV tracking, score arithmetic, date logic) is code, not an LLM agent.
- Every new module comes with tests in `tests/`.
