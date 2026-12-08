# tracker-age-index

`index.json` maps each tracker in Jackett and Prowlarr to the date it was first added to either project, plus its registrable domains. A daily job rebuilds it from full git clones of `Jackett/Jackett` and `Prowlarr/Indexers` (no GitHub API calls).

The date is a lower bound on tracker age: a tracker may be older than its first add.

```text
python3 build_index.py build --jackett <clone> --prowlarr <clone> --out index.json
python3 build_index.py update --state /var/lib/tracker-age-index
```

Fetch URL: `https://raw.githubusercontent.com/baker-scripts/tracker-age-index/main/index.json`
