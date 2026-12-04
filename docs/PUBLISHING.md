# Publish the first GitHub release

The source tree is ready to use as the repository root. It contains the stable
script, documented example config, pinned runtime requirements, tools, systemd
template, MIT license, notices, tests, and GitHub Actions workflow. `CHANGELOG.md`
starts at **1.0.0**, the initial public release.

Create an empty repository in your GitHub account, without adding a second README
or license. From the extracted `nws-to-tak/` directory, use your actual remote URL:

```bash
git init -b main
git add .
git status --short
git commit -m "Initial public release"
git remote add origin https://github.com/YOUR_ACCOUNT/nws-to-tak.git
git push -u origin main
git tag v1.0.0
git push origin v1.0.0
```

The ignore rules exclude personal config, runtime/cache, previews, environments,
and certificate/key files. Review the staged file list before committing; the
repository should contain `config.example.toml`, not your populated `config.toml`.
No GitHub account, repository address, credentials, or generated data are embedded
in the example. Git author identity must already be configured on your computer.

The Actions workflow runs after the push. Once checks pass, create a GitHub release
for tag `v1.0.0` and use the initial entry in `CHANGELOG.md` as the release notes.
GitHub supplies source archives automatically. There is no dependency binary,
runtime state, live alert snapshot, or certificate bundle to attach.

Local validation before publishing:

```bash
python tools/check_environment.py --config config.example.toml
python -m unittest discover -s tests -v
python nws_to_tak.py --version
```
