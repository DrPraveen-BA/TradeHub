# Published pages (refreshed by the scheduled cloud task)

| Page | Artifact slug | Source file after `bash cloud/refresh.sh` |
|---|---|---|
| TradeHub today (home page) | 6ccf8749-b9e0-4172-80dd-35c25ffdd814 | reports/site/index.html |
| TradeHub full dashboard (all tabs) | ee03f4e2-afd2-4d5d-bdd7-4668ba583656 | reports/latest.html |

Republish each with publish_files (slug + current base_version from get_artifact). Copy files under /home/claude first: files under /tmp can't be attached.
