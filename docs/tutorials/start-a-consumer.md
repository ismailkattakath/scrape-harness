# Start a consumer

A consumer is your own repository: it supplies the site-specific parts and takes the CLI, the
safety checks and the tooling from this flake.

```sh
nix flake init -t github:ismailkattakath/scrape-harness
```

The template ([`templates/default`](../../templates/default)) is a flake that uses
`scrape-harness.lib`, a source stub, record schemas, tests and a
`pipeline.toml`. Its `FILL-ME` values **refuse to load** until you replace
them, and the refusal names every one. Then:

1. Write your source plug-in and its schemas.
2. Set the data and state roots (outside any repository) in `.envrc.local`.
3. Run `<cli> claude-settings --write` to render the agent settings from
   `pipeline.toml`.
4. Run `<cli> claude-md --write` to fill the route table in `CLAUDE.md`. Then
   uncomment `claudeMd = ./CLAUDE.md;` in `flake.nix` to drift-check it.
5. `nix flake check`.

For a complete consumer, see the harness's own example:
[`examples/example_site`](../../examples/example_site) with the root
[`pipeline.toml`](../../pipeline.toml) (`examplesite`, on the synthetic site
`example.invalid`).
