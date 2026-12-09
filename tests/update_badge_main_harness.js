"use strict";

// Exercise the real badge main-process source with stubbed Electron, network,
// filesystem root, and child processes. The source calls
// installBlitzUnlockBadge(browserView) at the end, so this harness can drive
// the registered console signal exactly like the isolated renderer world does.

const fs = require("fs");
const os = require("os");
const path = require("path");
const vm = require("vm");
const crypto = require("crypto");
const { EventEmitter } = require("events");

const sourcePath = process.argv[2];
const scenario = process.argv[3] || "fast";
const patchVersion = process.argv[4] || "2.8.4";

if (!sourcePath) {
  process.stderr.write(
    "usage: node update_badge_main_harness.js SOURCE SCENARIO PATCH_VERSION\n"
  );
  process.exit(2);
}

const root = fs.mkdtempSync(path.join(os.tmpdir(), "blitz-badge-main-"));
const localAppData = path.join(root, "local appdata");
fs.mkdirSync(localAppData, { recursive: true });

const launcherPath = path.join(localAppData, "blitz-unlock", "bin", "blitz.cmd");
const usesLauncher =
  scenario !== "missing-launcher" &&
  scenario !== "missing-localappdata" &&
  scenario !== "checksum-mismatch";
if (usesLauncher) {
  fs.mkdirSync(path.dirname(launcherPath), { recursive: true });
  fs.writeFileSync(launcherPath, "@echo off\r\nexit /b 0\r\n");
}

const installer = Buffer.from("@echo off\r\necho fake install\r\n");
const checksum = crypto.createHash("sha256").update(installer).digest("hex");
const goodSums = Buffer.from(checksum + "  install.bat\n");
const badSums = Buffer.from("0".repeat(64) + "  install.bat\n");

const manifest = JSON.stringify({
  patch_version: "2.8.4",
  latest_blitz_version: "3.0.36",
  supported_versions: ["3.0.36"],
  release_url: "https://github.com/achrafguemati/blitz-unlock/releases/latest",
  download_url: "https://blitz.gg/download",
});

const httpRequests = [];

function fakeGet(url, options, callback) {
  const href = String(url);
  httpRequests.push(href);
  const req = new EventEmitter();
  req.setTimeout = function () {};
  req.destroy = function (error) {
    if (error) req.emit("error", error);
  };
  setImmediate(function () {
    const res = new EventEmitter();
    res.statusCode = 200;
    res.headers = {};
    res.setEncoding = function () {};
    res.resume = function () {};
    let body = null;
    if (href.indexOf("patch-manifest.json") !== -1) {
      body = manifest;
    } else if (href.indexOf("latest.yml") !== -1) {
      body = "version: 3.0.36\n";
    } else if (href.endsWith("/SHA256SUMS.txt")) {
      body = scenario === "checksum-mismatch" ? badSums : goodSums;
    } else if (href.endsWith("/install.bat")) {
      body = installer;
    } else {
      res.statusCode = 404;
    }
    callback(res);
    setImmediate(function () {
      if (body !== null) res.emit("data", body);
      res.emit("end");
    });
  });
  return req;
}

const browserView = {
  webContents: (function () {
    const listeners = {};
    const onceListeners = {};
    const sources = [];
    return {
      executeJavaScriptInIsolatedWorld: function (worldId, scripts) {
        sources.push(scripts[0].code);
        return Promise.resolve();
      },
      isDestroyed: function () {
        return false;
      },
      on: function (event, handler) {
        listeners[event] = handler;
      },
      once: function (event, handler) {
        onceListeners[event] = handler;
      },
      __listeners: listeners,
      __onceListeners: onceListeners,
      __sources: sources,
    };
  })(),
};

const spawnCalls = [];
const vbsCalls = [];
let firstExitResolve;
const firstExit = new Promise(function (resolve) {
  firstExitResolve = resolve;
});

const childProcess = {
  spawn: function (command, args, options) {
    const child = new EventEmitter();
    child.unref = function () {};
    spawnCalls.push({
      command: command,
      args: args.slice(),
      options: Object.assign({}, options),
    });
    if (command === "wscript.exe" && args.length) {
      vbsCalls.push({
        path: args[0],
        text: fs.readFileSync(args[0], "utf8"),
      });
    }
    setImmediate(function () {
      child.emit("spawn");
      if (scenario === "failed-fast") {
        setImmediate(function () {
          child.emit("exit", 1);
          if (spawnCalls.length === 1) firstExitResolve();
        });
      } else {
        setImmediate(function () {
          child.emit("exit", 0);
        });
      }
    });
    return child;
  },
};

const context = {
  console: {
    warn: function () {},
    log: function () {},
    error: function () {},
  },
  process: {
    platform: "win32",
    env:
      scenario === "missing-localappdata"
        ? {}
        : { LOCALAPPDATA: localAppData },
  },
  require: function (name) {
    if (name === "https") return { get: fakeGet };
    if (name === "child_process") return childProcess;
    if (name === "os") {
      return {
        tmpdir: function () {
          return root;
        },
      };
    }
    if (name === "fs") return fs;
    if (name === "path") return path;
    if (name === "crypto") return crypto;
    return require(name);
  },
  URL: URL,
  Buffer: Buffer,
  setTimeout: function () {
    return { unref: function () {} };
  },
  setInterval: function () {
    return { unref: function () {} };
  },
  clearInterval: function () {},
  app: {
    getVersion: function () {
      return "3.0.36";
    },
  },
  browserView: browserView,
};

let source = fs.readFileSync(sourcePath, "utf8");
source = source.replace('"__PATCH_VERSION__"', JSON.stringify(patchVersion));
source = source.replace("__RENDERER_JSON__", JSON.stringify(""));
vm.runInNewContext(source, context, { filename: sourcePath });

const wc = browserView.webContents;

function delay(ms) {
  return new Promise(function (resolve) {
    setTimeout(resolve, ms);
  });
}

async function waitFor(predicate, timeout) {
  const started = Date.now();
  while (Date.now() - started < (timeout || 1500)) {
    if (predicate()) return true;
    await delay(10);
  }
  return false;
}

function parseAction(text) {
  if (text.indexOf("blitz-unlock:action-result") === -1) return null;
  const marker = "detail:";
  const start = text.indexOf(marker);
  const end = text.indexOf("}));", start);
  if (start === -1 || end === -1) return null;
  try {
    return JSON.parse(text.slice(start + marker.length, end));
  } catch (e) {
    return null;
  }
}

(async function () {
  const loaded = wc.__listeners["did-finish-load"];
  if (!loaded) throw new Error("did-finish-load listener was not registered");
  loaded();

  const checked = await waitFor(function () {
    return wc.__sources.some(function (text) {
      return (
        text.indexOf("__blitzUnlockUpdate=") !== -1 &&
        text.indexOf('"checking":false') !== -1
      );
    });
  });
  if (!checked) throw new Error("badge check did not finish");

  let token = "";
  for (const text of wc.__sources) {
    const match = text.match(/__blitzUnlockBridgeToken=("[^"]+")/);
    if (match) {
      token = JSON.parse(match[1]);
      break;
    }
  }
  if (!token) throw new Error("bridge token was not delivered");

  function signal() {
    wc.__listeners["console-message"](
      {},
      "info",
      "blitz-unlock:run-installer:" + token
    );
  }

  if (scenario === "duplicate") {
    signal();
    signal();
    await waitFor(function () {
      return spawnCalls.length > 0;
    });
    await delay(100);
  } else if (scenario === "failed-fast") {
    signal();
    await firstExit;
    await delay(20);
    signal();
    await waitFor(function () {
      return spawnCalls.length >= 2;
    });
    await delay(100);
  } else {
    signal();
    await waitFor(function () {
      if (spawnCalls.length > 0) return true;
      return wc.__sources.some(function (text) {
        const result = parseAction(text);
        return result && !result.ok;
      });
    }, 2500);
    await delay(150);
  }

  const actions = wc.__sources.map(parseAction).filter(Boolean);
  process.stdout.write(
    JSON.stringify({
      scenario: scenario,
      patchVersion: patchVersion,
      launcherPath: launcherPath,
      spawnCalls: spawnCalls,
      vbsCalls: vbsCalls,
      actionResults: actions,
      httpRequests: httpRequests,
    })
  );
  fs.rmSync(root, { recursive: true, force: true });
})().catch(function (error) {
  process.stderr.write(
    String(error && error.stack ? error.stack : error) + "\n"
  );
  try {
    fs.rmSync(root, { recursive: true, force: true });
  } catch (e) {}
  process.exitCode = 1;
});
