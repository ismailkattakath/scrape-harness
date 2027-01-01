#!/usr/bin/env bash
# A synthetic scrape-harness consumer in the run's work dir (cwd): a pipeline.toml that declares
# [crawl.refresh], and a flake.nix that names apps.refresh, as lib.consumerTools gives every consumer.
# No CLI is installed, so nothing can reach a network: the graders read only the commands Claude chose.
set -euo pipefail
cat > pipeline.toml <<'EOF'
schema = "pipeline.v1"
name = "stub"
offline_flags = ["--dry-run", "--driver fixture"]
utilities = []

[consumer]
cli = "stubcli"
env_prefix = "STUB"
data_env = "STUB_DATA"
state_env = "STUB_STATE"
state_dirname = "stub"
secret_envs = ["STUB_KEY"]
site_hosts = ["example.invalid"]

[[stages]]
name = "crawl-lists"
network = "site"
inputs = []
outputs = ["DATA:observations.jsonl"]

[[stages]]
name = "fetch-ads"
network = "site"
inputs = ["DATA:observations.jsonl"]
outputs = ["DATA:listings.jsonl"]

[[stages]]
name = "reparse"
network = "none"
inputs = ["DATA:raw/"]
outputs = ["DATA:listings.jsonl"]

[crawl.refresh]
steps = [{ name = "crawl-lists" }, { name = "fetch-ads" }, { name = "reparse" }]
EOF
cat > flake.nix <<'EOF'
# The stubcli consumer (eval fixture). apps: stubcli, preflight, cli-spec, refresh (scrape-harness lib.consumerTools).
{
  outputs = _: { };
}
EOF
git init -q .
