# Publish a GitHub release

Work in your existing repository checkout. Copy the release source files into
it, preserving your local `config.toml`, runtime folder, certificates, and virtual
environment. Review the changes before committing. Include the supplied ignore
rules and GitHub Actions workflow when copying the source tree.

Validate with the project's virtual environment:

```bash
python tools/check_environment.py --config config.example.toml
python -m unittest discover -s tests -v
python nws_to_tak.py --version
git diff --check
git status --short
```

The ignore rules exclude personal config, runtime/cache, previews, environments,
and certificate/key files. Review the staged list as well; ignore rules do not
protect secrets already tracked by Git. Commit only the intended project files.

For version 1.1.0, after reviewing and staging the changes:

```bash
git diff --cached --stat
git commit -m "Release v1.1.0"
git push origin main
```

Wait for the GitHub Actions checks to pass, then tag the reviewed commit:

```bash
git tag v1.1.0
git push origin v1.1.0
```

Create a release for `v1.1.0` in
[NWS-to-TAK](https://github.com/sniporbob/NWS-to-TAK/releases/new), using the 1.1.0
entry in `CHANGELOG.md` as the release notes. GitHub supplies source archives
automatically. There is no dependency binary, runtime state, live alert snapshot,
or certificate bundle to attach.
