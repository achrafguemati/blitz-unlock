# Background Badge Updates Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Badge-triggered Blitz updates run hidden, never pause, and skip the redundant blitz-unlock wheel reinstall when the running patch is already current.

**Architecture:** Keep the existing verified `install.bat` fallback but spawn it hidden with `--yes`. Add a fast path that runs the installed `%LOCALAPPDATA%\blitz-unlock\bin\blitz.cmd upgrade` directly when `patchLatest` equals the running `PATCH_VERSION`. Report spawn and non-zero exit failures through the existing badge action channel.

**Tech Stack:** Electron main/renderer JavaScript, Node child_process, Python patch generator and pytest, PowerShell release checks.

**Spec:** `docs/superpowers/specs/2026-12-09-background-update-design.md`

## Global Constraints

- Windows-only auto update; other platforms keep the existing "Windows only" message.
- No visible console window and no keypress for badge-triggered updates.
- The fallback must run the checksum-verified `install.bat` with `--yes`.
- The fast path is allowed only when `patchLatest === PATCH_VERSION` and the installed launcher exists.
- Keep all-or-nothing patching, rollback, and the 10s launch check unchanged.
- Keep `install.bat` ASCII/CRLF; do not edit it for this release.
- Release version is `2.8.4`; bump `pyproject.toml`, `src/blitz_cli/_version.py`, and `patch-manifest.json`.
- Do not modify or relaunch the user's running Blitz until the final release retest.

## Review Focus

- A launcher path containing spaces must still run correctly.
- `LOCALAPPDATA` missing or the launcher absent must fall back safely, not throw.
- A patch version older than `patchLatest` must use the verified installer, not the launcher.
- A child that exits non-zero must clear the in-progress state and show a retry message.
- A repeated click while an updater is starting must not spawn a second updater.

---

### Task 1: Hidden updater and fast path

**Files:**
- Modify: `tools/update_badge_main.js`
- Test: `tests/test_update_badge.py`

**Interfaces:**
- Consumes: existing `spawnDetached`, `cleanVersion`, `PATCH_VERSION`, `RELEASE_DOWNLOAD_BASE`, `INSTALLER_NAME`, `cache.payload.patchLatest`.
- Produces: `installedLauncherPath(): string`, `canUseInstalledLauncher(releaseVersion: string): boolean`, `openLauncher(launcherPath: string): Promise<ChildProcess>`, `openInstaller(scriptPath: string): Promise<ChildProcess>`, and `spawnDetached(command, args, options): Promise<ChildProcess>`.

- [ ] **Step 1: Write the failing tests**

Add to `tests/test_update_badge.py`:

```python
def test_update_badge_updater_is_hidden_and_non_interactive():
    main = MAIN_SOURCE.read_text(encoding="utf-8")

    assert "windowsHide: true" in main
    assert '"/d", "/c"' in main
    assert '"--yes"' in main
    assert '"/k"' not in main
    assert "terminal window" not in main


def test_update_badge_skips_reinstall_when_patch_is_current():
    main = MAIN_SOURCE.read_text(encoding="utf-8")

    assert "installedLauncherPath" in main
    assert "canUseInstalledLauncher" in main
    assert "cleanVersion(releaseVersion) === cleanVersion(PATCH_VERSION)" in main
    assert "if (!base) return \"\";" in main
    assert "existsSync" in main
    assert 'path.join(base, "blitz-unlock", "bin", "blitz.cmd")' in main
    assert '["/d", "/c", launcherPath, "upgrade"]' in main

    fast = main.index("canUseInstalledLauncher(releaseVersion)")
    verified = main.index("fetchBuffer(releaseBase + INSTALLER_NAME)")
    assert fast < verified

    assert "if (installerInFlight || installerStarted) return;" in main
    assert "child.once(\"exit\"" in main
    assert "The update is running in the background." in main
    assert "stopped before finishing" in main
```

- [ ] **Step 2: Run the new tests and confirm they fail**

Run: `$env:PYTHONPATH="src"; python -m pytest tests/test_update_badge.py -k "hidden_and_non_interactive or skips_reinstall" -v`

Expected: both tests fail because `windowsHide`, `installedLauncherPath`, and the background copy do not exist yet.

- [ ] **Step 3: Implement the updater changes**

In `tools/update_badge_main.js`:

1. Make `spawnDetached` resolve the child instead of `undefined`:

```js
child.once("spawn", () => {
  child.unref();
  resolve(child);
});
```

2. Replace `openInstaller` with a hidden, non-interactive fallback:

```js
const openInstaller = (scriptPath) => {
  const path = require("path");

  if (process.platform !== "win32") {
    return Promise.reject(
      new Error("automatic updates are available on Windows only")
    );
  }

  // /c closes the console when the script exits; --yes suppresses the
  // install.bat pause. windowsHide keeps the console off screen entirely.
  return spawnDetached(
    "cmd.exe",
    ["/d", "/c", path.basename(scriptPath), "--yes"],
    { cwd: path.dirname(scriptPath), windowsHide: true }
  );
};
```

3. Add the launcher helpers before `openInstaller`:

```js
const installedLauncherPath = () => {
  const path = require("path");
  const base = process.env.LOCALAPPDATA;
  if (!base) return "";
  return path.join(base, "blitz-unlock", "bin", "blitz.cmd");
};

const canUseInstalledLauncher = (releaseVersion) => {
  if (cleanVersion(releaseVersion) !== cleanVersion(PATCH_VERSION)) return false;
  const launcher = installedLauncherPath();
  return !!launcher && require("fs").existsSync(launcher);
};

const openLauncher = (launcherPath) => {
  if (process.platform !== "win32") {
    return Promise.reject(
      new Error("automatic updates are available on Windows only")
    );
  }

  return spawnDetached("cmd.exe", ["/d", "/c", launcherPath, "upgrade"], {
    windowsHide: true,
  });
};
```

4. Add a shared start handler inside `startInstaller` after `releaseVersion`:

```js
const begin = (childPromise, startMessage) =>
  childPromise.then((child) => {
    installerStarted = true;
    child.once("exit", (code) => {
      if (code) {
        installerStarted = false;
        sendActionResult(
          false,
          "The update stopped before finishing. Open Release notes to install manually."
        );
      }
    });
    sendActionResult(
      true,
      "The update is running in the background. Blitz will restart when it finishes."
    );
  });
```

Use `begin` for both paths. Start the background message before the promise:

```js
sendActionResult(true, startMessage);
return begin(childPromise).catch((error) => {
  const reason = error && error.message ? error.message : "unknown error";
  sendActionResult(
    false,
    "Could not start the update (" + reason + "). Open Release notes to install manually."
  );
}).finally(() => { installerInFlight = false; });
```

5. Branch before any release download:

```js
if (canUseInstalledLauncher(releaseVersion)) {
  installerInFlight = true;
  sendActionResult(true, "Starting the update in the background...");
  return begin(openLauncher(installedLauncherPath()))
    .catch((error) => {
      const reason = error && error.message ? error.message : "unknown error";
      sendActionResult(
        false,
        "Could not start the update (" + reason + "). Open Release notes to install manually."
      );
    })
    .finally(() => { installerInFlight = false; });
}
```

6. In the existing verified path, keep the download, checksum check, temp
   write, and `openInstaller(scriptPath)`. Change only the pre-spawn message to
   `"Opening the verified installer in the background..."` and the post-spawn
   message to `"The update is running in the background. Blitz will restart when it finishes."`.

- [ ] **Step 4: Run the focused tests**

Run: `$env:PYTHONPATH="src"; python -m pytest tests/test_update_badge.py -k "hidden_and_non_interactive or skips_reinstall" -v`

Expected: both pass.

- [ ] **Step 5: Run the badge test file**

Run: `$env:PYTHONPATH="src"; python -m pytest tests/test_update_badge.py -q`

Expected: all tests pass.

- [ ] **Step 6: Commit**

```bash
git add tools/update_badge_main.js tests/test_update_badge.py
git commit -m "Run badge updates hidden with a fast launcher path"
```

### Task 2: Background wording in the badge

**Files:**
- Modify: `tools/update_badge_renderer.js:17-18,52-55,~814-820`
- Modify: `README.md:273`
- Test: `tests/test_update_badge.py`

**Interfaces:**
- Consumes: existing `DEFAULT_ACTION_MESSAGE`, `action.message`, panel footer.
- Produces: exact copy "The update is running in the background." and "Blitz will restart when it finishes." with no "terminal window" text.

- [ ] **Step 1: Write the failing test**

```python
def test_update_badge_describes_background_updates():
    renderer = RENDERER_SOURCE.read_text(encoding="utf-8")

    assert "terminal window" not in renderer
    assert "updates Blitz in the background" in renderer
    assert "The update is running in the background." in renderer
    assert "Blitz will restart when it finishes." in renderer
```

- [ ] **Step 2: Run it and confirm it fails**

Run: `$env:PYTHONPATH="src"; python -m pytest tests/test_update_badge.py::test_update_badge_describes_background_updates -v`

Expected: fails on `"terminal window"`.

- [ ] **Step 3: Replace the copy**

- `DEFAULT_ACTION_MESSAGE`:

```js
"Downloads the official, checksum-verified installer and updates Blitz in the background. Blitz will close and reopen."
```

- Initial action message:

```js
message: state && state.installing ? "The update is running in the background." : "",
```

- Panel footer:

```js
"The update is running in the background. Blitz will restart when it finishes."
```

- README step 3:

```markdown
3. Updates Blitz in the background and restarts it. It reapplies the patches
```

- [ ] **Step 4: Run the copy test and the badge test file**

Run: `$env:PYTHONPATH="src"; python -m pytest tests/test_update_badge.py -q`

Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add tools/update_badge_renderer.js tests/test_update_badge.py README.md
git commit -m "Describe badge updates as background work"
```

### Task 3: Version, changelog, generated patch, and checks

**Files:**
- Modify: `pyproject.toml`, `src/blitz_cli/_version.py`, `patch-manifest.json`, `CHANGELOG.md`
- Regenerate: `src/blitz_cli/patches/update-badge.json`
- Test: full suite

**Interfaces:**
- Consumes: completed renderer and main changes.
- Produces: installable `2.8.4` patch with `PATCH_VERSION = "2.8.4"`.

- [ ] **Step 1: Bump the version**

Set `2.8.4` in all three version files and set `patch-manifest.json` `updated_at` to `2026-12-09T00:00:00Z`. Leave `latest_blitz_version` and `supported_versions` unchanged.

- [ ] **Step 2: Add the changelog entry**

```markdown
## [2.8.4] — 2026-12-09

### Changed
- Badge-triggered updates now run hidden, with no console window and no
  end-of-script pause.
- When the running patch is already the latest release, the badge runs the
  installed launcher directly instead of downloading and reinstalling the same
  wheel. This removes the repetitive pip work from the update.
- Updater failures now clear the in-progress state and explain that the update
  stopped, instead of leaving the badge on "Updating..." forever.
```

- [ ] **Step 3: Regenerate the badge patch**

Run: `py -3.12 tools/build_update_badge.py`

- [ ] **Step 4: Run all checks**

```powershell
$env:PYTHONPATH="src"
python -m pytest -q
python -m ruff check .
python -m black --check .
python -m mypy src
py -3.12 tools/build_update_badge.py --check
git diff --check
```

Expected: 133+ tests pass; Ruff, Black, mypy, generated-patch check, and diff check clean. The only allowed warning is Git's LF/CRLF notice for the generated patch.

- [ ] **Step 5: Commit**

```bash
git add CHANGELOG.md README.md patch-manifest.json pyproject.toml src/blitz_cli/_version.py src/blitz_cli/patches/update-badge.json docs/superpowers/specs docs/superpowers/plans
git commit -m "Release 2.8.4: background badge updates"
```

### Task 4: Retest, ship, and verify

**Files:**
- No product edits; git and GitHub release operations only.

**Interfaces:**
- Consumes: committed `2.8.4`.
- Produces: tagged release `v2.8.4` and a measured background update retest.

- [ ] **Step 1: Verify the fast path locally without touching Blitz**

Run the launcher hidden through Node:

```powershell
node -e "const {spawn}=require('child_process'); const p=process.env.LOCALAPPDATA+'\\blitz-unlock\\bin\\blitz.cmd'; const t=Date.now(); const c=spawn('cmd.exe',['/d','/c',p,'--help'],{windowsHide:true}); c.on('exit',code=>console.log('exit',code,'ms',Date.now()-t));"
```

Expected: no window, exit 0, elapsed printed.

- [ ] **Step 2: Create and merge the release PR**

```powershell
git checkout -b release/2.8.4
git push -u origin release/2.8.4
gh pr create --title "Release 2.8.4: background badge updates" --body-file C:\Users\achra\AppData\Local\Temp\opencode\pr-284.md
gh run watch <PR-run-id> --exit-status
gh pr merge <PR-number> --merge --delete-branch
git checkout main
git pull --ff-only
```

Expected: all PR jobs pass; merge succeeds.

- [ ] **Step 3: Tag and watch the release**

```powershell
git tag -a v2.8.4 -m "blitz-unlock 2.8.4"
git push origin v2.8.4
gh run list --limit 3 --json databaseId,workflowName,headBranch,status,conclusion
gh run watch <release-run-id> --exit-status
```

Expected: Release workflow passes and publishes non-draft, non-prerelease assets.

- [ ] **Step 4: Verify the published assets**

Download to a fresh temp directory and check:

- `SHA256SUMS.txt` matches every asset.
- `install.bat` is 24,938 bytes, ASCII, CRLF-only.
- The wheel's `blitz_cli/patches/update-badge.json` has `PATCH_VERSION = "2.8.4"`, `windowsHide: true`, `/d`, `/c`, `--yes`, `installedLauncherPath`, the background copy, and no `terminal window`.
- `gh attestation verify` passes.

- [ ] **Step 5: Apply the released patch to the live Blitz and retest**

Run the released installer or wheel with `patch`, then confirm:

- Blitz 3.0.36 patched with `PATCH_VERSION = "2.8.4"`.
- The badge starts a hidden updater and shows background wording.
- Measure the fast launcher path (`blitz.cmd upgrade`) and report the elapsed time against the previous ~109s update.

- [ ] **Step 6: Confirm final state**

`git status` clean, `main` at the merge commit, tag `v2.8.4`, live manifest `patch_version: 2.8.4`.
