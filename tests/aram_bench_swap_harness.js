const path = require("path");
const { EventEmitter } = require("events");

const fixturePath = process.argv[2];
const withCdp = process.argv[3] === "with-cdp";
const createBrowserView = require(path.resolve(fixturePath));

const commands = [];
const fulfilled = [];
const continued = [];
const logs = [];
const responses = new Map();

class FakeDebugger extends EventEmitter {
  constructor() {
    super();
    this.attached = false;
  }

  isAttached() {
    return this.attached;
  }

  attach(version) {
    this.attached = true;
    commands.push({ method: "debugger.attach", version: version });
  }

  sendCommand(method, params) {
    commands.push({
      method: method,
      requestId: params && params.requestId,
      patterns: params && params.patterns,
      bypass: params && params.bypass,
    });
    if (method === "Fetch.getResponseBody") {
      const response = responses.get(params.requestId);
      if (!response || response.failBody) {
        return Promise.reject(new Error("No response body"));
      }
      return Promise.resolve({
        body: response.body,
        base64Encoded: Boolean(response.base64Encoded),
      });
    }
    if (method === "Fetch.fulfillRequest") {
      fulfilled.push({
        requestId: params.requestId,
        responseCode: params.responseCode,
        responseHeaders: params.responseHeaders,
        body: Buffer.from(params.body, "base64").toString("utf8"),
      });
      return Promise.resolve({});
    }
    if (method === "Fetch.continueRequest") {
      continued.push(params.requestId);
      return Promise.resolve({});
    }
    return Promise.resolve({});
  }
}

function settle() {
  return new Promise(function (resolve) {
    setImmediate(function () {
      setTimeout(resolve, 5);
    });
  });
}

async function emitPaused(requestId, url, status, headers, response) {
  if (response) responses.set(requestId, response);
  debuggerObj.emit("message", {}, "Fetch.requestPaused", {
    requestId: requestId,
    request: { url: url },
    responseStatusCode: status,
    responseHeaders: headers,
  });
  await settle();
}

const debuggerObj = new FakeDebugger();
const webContents = new EventEmitter();
webContents.debugger = debuggerObj;
webContents.loadURL = function () {};
webContents.executeJavaScript = function () {
  return Promise.resolve();
};
const browserView = { webContents: webContents };
const log = {
  info: function () {
    logs.push(["info"].concat(Array.prototype.slice.call(arguments)));
  },
  warn: function () {
    logs.push(["warn"].concat(Array.prototype.slice.call(arguments)));
  },
  error: function () {
    logs.push(["error"].concat(Array.prototype.slice.call(arguments)));
  },
};

const BENCH_SIGNATURE =
  "var E=2500;function D(e){return e?{benchChampions:" +
  "e.benchChampions.map(({championId:e})=>({championId:e}))}:null}";
const SUFFIX = "export{E as n};";

const AUTH_BODY = JSON.stringify({
  data: {
    me: { roles: [] },
    defaultSummoner: {},
    summoners: [],
  },
});

(async () => {
  createBrowserView(
    { browserView: browserView, log: log, overrideUserAgent: function () {} },
    "https://blitzapp.gg/v3.0.41/"
  );
  await settle();

  await emitPaused(
    "auth-1",
    "https://auth.blitz.gg/graphql?op=test",
    200,
    [{ name: "content-type", value: "application/json; charset=utf-8" }],
    { body: AUTH_BODY, base64Encoded: false }
  );

  await emitPaused(
    "chunk-1",
    "https://blitz-desktop.blitz.gg/3.0.41/_app/immutable/chunks/BoOjVVBg.js?v=1",
    200,
    [
      { name: "content-type", value: "application/javascript" },
      { name: "content-length", value: "999" },
      { name: "content-encoding", value: "gzip" },
      { name: "transfer-encoding", value: "chunked" },
      { name: "x-test", value: "keep" },
    ],
    { body: BENCH_SIGNATURE + SUFFIX, base64Encoded: false }
  );

  await emitPaused(
    "chunk-2",
    "https://blitz-desktop.blitz.gg/3.0.41/_app/immutable/chunks/BoOjVVBg.js?v=2",
    200,
    [{ name: "Content-Type", value: "text/javascript" }],
    {
      body: Buffer.from(BENCH_SIGNATURE + SUFFIX, "utf8").toString("base64"),
      base64Encoded: true,
    }
  );

  await emitPaused(
    "chunk-3",
    "https://blitz-desktop.blitz.gg/3.0.41/_app/immutable/chunks/NoSig.js",
    200,
    [{ name: "content-type", value: "application/javascript" }],
    { body: "export const answer = 42;", base64Encoded: false }
  );

  await emitPaused(
    "chunk-4",
    "https://blitz-desktop.blitz.gg/3.0.41/_app/immutable/chunks/BoOjVVBg.js?v=4",
    500,
    [{ name: "content-type", value: "application/javascript" }],
    { body: BENCH_SIGNATURE + SUFFIX, base64Encoded: false }
  );

  await emitPaused(
    "chunk-5",
    "https://blitz-desktop.blitz.gg/3.0.41/_app/immutable/chunks/BoOjVVBg.js?v=5",
    200,
    [{ name: "content-type", value: "application/javascript" }],
    { failBody: true }
  );

  await emitPaused(
    "other-1",
    "https://blitz-desktop.blitz.gg/3.0.41/assets/BoOjVVBg.js",
    200,
    [{ name: "content-type", value: "application/javascript" }],
    { body: BENCH_SIGNATURE + SUFFIX, base64Encoded: false }
  );

  process.stdout.write(
    JSON.stringify({
      withCdp: withCdp,
      commands: commands,
      fulfilled: fulfilled,
      continued: continued,
      logs: logs,
    })
  );
})().catch(function (error) {
  process.stderr.write(String(error && error.stack ? error.stack : error) + "\n");
  process.exitCode = 1;
});
