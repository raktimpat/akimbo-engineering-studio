"""Trusted versioning and release workflow; model cannot modify these files."""
BUILD = r'''import hashlib, pathlib, zipfile, sys
root=pathlib.Path(__file__).resolve().parent.parent
out=pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
file=out/"project-0.1.0.pyz"
with zipfile.ZipFile(file,"x",compression=zipfile.ZIP_STORED) as archive:
    info=zipfile.ZipInfo("__main__.py",(1980,1,1,0,0,0))
    info.create_system=3; info.external_attr=0o100644<<16
    archive.writestr(info,(root/"src/main.py").read_bytes())
(out/(file.name+".sha256")).write_text(hashlib.sha256(file.read_bytes()).hexdigest()+"  "+file.name+"\n",encoding="ascii")
'''
WORKFLOW = r'''name: Studio checks and release
on:
  pull_request:
  push:
    branches: [DEFAULT_BRANCH]
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683
        with:
          persist-credentials: false
      - name: Unit tests (no deployment credentials)
        run: |
          python3 -I .studio/test.py
          git diff --exit-code
      - name: Build and smoke test package
        run: |
          set -euo pipefail
          python3 -I .studio/build.py "$RUNNER_TEMP/build"
          python3 -I "$RUNNER_TEMP/build/project-0.1.0.pyz" --help
  release:
    if: github.event_name == 'push' && github.ref == 'refs/heads/DEFAULT_BRANCH'
    needs: test
    runs-on: ubuntu-24.04
    timeout-minutes: 5
    permissions:
      contents: write
    concurrency:
      group: studio-release
      cancel-in-progress: false
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683
        with:
          persist-credentials: false
      - name: Package source as data (never execute generated code here)
        run: python3 -I .studio/build.py "$RUNNER_TEMP/build"
      - name: Create and verify release
        env:
          GH_TOKEN: ${{ github.token }}
        run: |
          set -euo pipefail
          test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
          tag=v0.1.0
          gh api --method POST "repos/$GITHUB_REPOSITORY/git/refs" -f ref="refs/tags/$tag" -f sha="$GITHUB_SHA" >/dev/null
          test "$(gh api "repos/$GITHUB_REPOSITORY/git/ref/tags/$tag" --jq .object.sha)" = "$GITHUB_SHA"
          gh release create "$tag" "$RUNNER_TEMP/build/"* --repo "$GITHUB_REPOSITORY" --verify-tag --draft --title "v0.1.0" --notes "Tested source package for $GITHUB_SHA."
          for dir in draft published; do
            mkdir "$RUNNER_TEMP/$dir"
            if [ "$dir" = published ]; then gh release edit "$tag" --repo "$GITHUB_REPOSITORY" --draft=false; fi
            gh release download "$tag" --repo "$GITHUB_REPOSITORY" --dir "$RUNNER_TEMP/$dir"
            diff -r "$RUNNER_TEMP/build" "$RUNNER_TEMP/$dir"
            (cd "$RUNNER_TEMP/$dir" && sha256sum -c project-0.1.0.pyz.sha256)
          done
          test "$(gh release view "$tag" --repo "$GITHUB_REPOSITORY" --json isDraft --jq .isDraft)" = false
'''
TEST = r'''import pathlib, unittest
root = pathlib.Path(__file__).resolve().parent.parent
suite = unittest.defaultTestLoader.discover(str(root / "tests"))
if suite.countTestCases() < 3:
    raise SystemExit("At least three tests required")
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
'''

def trusted_files(branch):
    if branch not in {"main","master"}:
        raise ValueError("Unexpected default branch")
    return {".github/workflows/studio.yml": WORKFLOW.replace("DEFAULT_BRANCH",branch),
            ".studio/build.py":BUILD, ".studio/test.py":TEST, ".gitignore":"__pycache__/\n*.pyc\n.env\n.env.*\n*.pem\n*.key\n"}
