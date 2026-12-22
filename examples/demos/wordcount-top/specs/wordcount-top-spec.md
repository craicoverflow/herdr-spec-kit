---
type: spec
jira:
title: Show the most common words with wordcount --top
status: approved
tags: [demo]
created: 2026-12-22
plan: "[[wordcount-top-plan]]"
tasks: "[[wordcount-top-tasks]]"
overrides: ""
---

# Spec: Show the most common words with `wordcount --top`

A small command-line tool counts the words in a text file. This adds `--top N`, which lists the N most
frequent words instead of only the total. It is a demo of the spec-kit workflow, so the feature is kept small
on purpose.

## Objective

### Problem

- `wordcount` prints one number, the total. Writers who want to know which words they lean on have to
  pipe the text through other tools.

### Users

A writer or developer who runs `wordcount` on notes, essays or logs from a terminal.

### What it does

1. `wordcount FILE` keeps its current output: the total word count on one line.
2. `wordcount --top N FILE` prints the N most frequent words, one per line, as `<count> <word>`, most
   frequent first.
3. Words are compared case-insensitively. Punctuation at the start or end of a word is ignored, so `Cat,`
   and `cat` count as one word.
4. Ties are ordered alphabetically, so the output is the same every run.
5. If N is larger than the number of distinct words, every distinct word is listed.
6. `--top` with a value below 1, or a missing file, exits with status 2 and a one-line message on stderr.

## Decisions

1. **Standard library only.** The tool has no dependencies, so it installs with a file copy. `collections`
   and `argparse` are enough.
2. **Case-insensitive, punctuation-trimmed.** Matches what a writer expects. Full Unicode word segmentation
   is out of scope.
3. **Plain text output.** No JSON or colour, so the output pipes into `head` and `sort` without surprises.

## Commands

```text
Build:  n/a (single Python file, no build step)
Test:   python3 -m unittest discover -s tests -v
Lint:   python3 -m pyflakes wordcount.py tests
Dev:    python3 wordcount.py --top 5 notes.txt
```

## Project structure

```text
wordcount.py          → the command: argument parsing and output
wordcount_core.py     → count_words(text) and top_words(counts, n), pure functions
tests/                → unit tests for the core, plus CLI tests on temporary files
```

## Code style

```python
def top_words(counts, n):
    """Return up to n (word, count) pairs, most frequent first, ties alphabetical."""
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
```

Python 3.9 or later. Type hints on public functions. No classes unless a test needs one.

## Testing strategy

- Framework: `unittest` from the standard library.
- Unit tests in `tests/test_core.py` for normalising words, ties and the N-larger-than-vocabulary case.
- CLI tests in `tests/test_cli.py` that run `wordcount.py` on a temporary file and check stdout, stderr and
  the exit code.

## Acceptance criteria

- [ ] `wordcount FILE` prints the same total as before this change.
- [ ] `wordcount --top 3 FILE` lists three lines in `<count> <word>` form, most frequent first.
- [ ] `Cat,` and `cat` are counted as one word.
- [ ] Words with equal counts appear in alphabetical order.
- [ ] `--top 0` and `--top 2 missing.txt` exit with status 2 and print one line to stderr.
- [ ] The README describes `--top` with one example.

## Verifying it live

Run `python3 wordcount.py --top 5` on this spec file. The five most common words should match a manual
count, with the same words in the same order on every run.

## Boundaries

- **Always:** keep the output format of the total unchanged; keep the standard-library-only rule.
- **Ask first:** adding a dependency, or a new output format.
- **Never:** read the file more than once; print partial output before an error.

## Open questions

- None for the demo.

## Out of scope

- Stop-word lists, stemming, and language-specific tokenising.
- Reading from standard input.
- Any change to the total-count output.
