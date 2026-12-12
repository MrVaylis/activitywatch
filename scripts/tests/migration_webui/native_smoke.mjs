import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { request as httpRequest } from "node:http";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { setTimeout as delay } from "node:timers/promises";
import { sha256 as digest, verifyPortableArtifact, verifyReleaseManifest } from "./release_identity.mjs";

const [engine, screenshot] = process.argv.slice(2);
const { AW_PLAYWRIGHT, AW_CHROMIUM } = process.env;
assert.ok(
  engine && AW_PLAYWRIGHT && AW_CHROMIUM,
  "Set AW_PLAYWRIGHT, AW_CHROMIUM and pass the aw-engine binary",
);
const { chromium } = await import(pathToFileURL(resolve(AW_PLAYWRIGHT)).href);
const evidencePath = process.env.AW_TEST_RELEASE_EVIDENCE;
const manifestPath = process.env.AW_TEST_RELEASE_MANIFEST;
const signaturePath = process.env.AW_TEST_RELEASE_SIGNATURE;
const publicKeyPath = process.env.AW_TEST_RELEASE_PUBLIC_KEY;
const expectedKey = process.env.AW_TEST_RELEASE_KEY_SHA256;
const releaseInputs = [evidencePath, manifestPath, signaturePath, publicKeyPath, expectedKey];
assert.ok(releaseInputs.every(Boolean) || releaseInputs.every((value) => value === undefined), "Provide all five release acceptance inputs, or none");
const approvedManifest = manifestPath
  ? verifyReleaseManifest(await readFile(resolve(manifestPath)), await readFile(resolve(signaturePath)),
      await readFile(resolve(publicKeyPath)), expectedKey)
  : null;
const approvedEngine = approvedManifest ? await readFile(resolve(engine)) : null;
if (approvedEngine) verifyPortableArtifact(approvedManifest, "aw-engine.exe", approvedEngine);

const probe = createServer();
probe.listen(0, "127.0.0.1");
await once(probe, "listening");
const { port } = probe.address();
await new Promise((done, reject) =>
  probe.close((error) => (error ? reject(error) : done())),
);

const profile = await mkdtemp(join(tmpdir(), "aw-native-smoke-"));
let executable = resolve(engine);
if (approvedEngine) {
  // Запускаем копию именно проверенных байтов, а не заново открытый исходный путь.
  executable = join(profile, "aw-engine.exe");
  try {
    await writeFile(executable, approvedEngine, { flag: "wx", mode: 0o700 });
    verifyPortableArtifact(approvedManifest, "aw-engine.exe", await readFile(executable));
  } catch (error) {
    await rm(profile, { recursive: true, force: true });
    throw error;
  }
}
const durable = process.env.AW_TEST_NATIVE_DURABLE === "1";
const origin = `http://127.0.0.1:${port}`;
const commandEnv = Object.fromEntries(
  Object.entries(process.env).filter(([key]) => !/^AW_/i.test(key)),
);
const server = spawn(executable, [], {
  cwd: profile,
  env: {
    ...commandEnv,
    HOME: profile,
    USERPROFILE: profile,
    APPDATA: join(profile, "roaming"),
    LOCALAPPDATA: join(profile, "local"),
    XDG_CONFIG_HOME: join(profile, "config"),
    XDG_DATA_HOME: join(profile, "data"),
    XDG_CACHE_HOME: join(profile, "cache"),
    AW_ENGINE_PORT: String(port),
    ...(durable ? { AW_ENGINE_WRITE_DIR: join(profile, "native") } : {}),
  },
  stdio: ["ignore", "ignore", "pipe"],
});
let serverLog = "";
server.stderr.setEncoding("utf8").on("data", (data) => {
  serverLog += data;
});
let spawnError;
server.once("error", (error) => {
  spawnError = error;
});
let browser;
let page;

const fetchPath = (path, init = {}) =>
  fetch(origin + path, {
    redirect: "manual",
    signal: AbortSignal.timeout(5_000),
    ...init,
  });

async function checkError(path, status, code, init) {
  const response = await fetchPath(path, init);
  assert.equal(response.status, status, path);
  assert.match(response.headers.get("content-type"), /application\/json/, path);
  assert.equal((await response.json()).error.code, code, path);
  return response.headers;
}

async function checkRevalidation(path, contentType) {
  const response = await fetchPath(path);
  assert.equal(response.status, 200, path);
  assert.match(response.headers.get("content-type"), contentType, path);
  assert.equal(response.headers.get("cache-control"), "no-cache", path);
  const tag = response.headers.get("etag");
  assert.ok(tag, path);
  const length = (await response.arrayBuffer()).byteLength;
  assert.ok(length > 0, path);
  assert.equal(Number(response.headers.get("content-length")), length, path);

  const cached = await fetchPath(path, {
    headers: { "If-None-Match": `"old", ${tag.replace(/^W\//, "")}` },
  });
  assert.equal(cached.status, 304, path);
  assert.equal(cached.headers.get("etag"), tag, path);
  assert.equal(await cached.text(), "", path);

  const head = await fetchPath(path, { method: "HEAD" });
  assert.equal(head.status, 200, path);
  assert.equal(Number(head.headers.get("content-length")), length, path);
  assert.equal(await head.text(), "", path);
}

try {
  const readyBy = Date.now() + 10_000;
  while (!serverLog.includes(`aw-engine listening on ${origin}`)) {
    if (spawnError) throw spawnError;
    assert.ok(
      server.exitCode === null && Date.now() < readyBy,
      serverLog || "aw-engine startup timed out",
    );
    await delay(25);
  }
  const health = await fetchPath("/api/v1/health");
  assert.equal(health.status, 200);
  assert.equal((await health.json()).api_version, "v1");
  const infoResponse = await fetchPath("/api/v1/info");
  assert.equal(infoResponse.status, 200);
  const engineInfo = await infoResponse.json();
  assert.equal(engineInfo.api_version, "v1");
  assert.equal(engineInfo.mode, durable ? "durable" : "synthetic");
  assert.equal(engineInfo.durable_writes, durable);
  const identity = engineInfo.profile_id;
  const boundApi = "/api/v1/profile-bound";

  if (durable) {
    assert.match(identity, /^[a-f0-9]{32}$/);
    const bucket = `${boundApi}/buckets/aw-engine.synthetic`;
    const headers = { "Content-Type": "application/json", "X-AW-Profile-Id": identity };
    const post = (path, body) => fetchPath(path, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });
    assert.equal((await post(bucket, { type: "currentwindow", client: "smoke", hostname: "!local" })).status, 200);
    const events = Array.from({ length: 105 }, (_, index) => ({
      timestamp: new Date(Date.UTC(2025, 0, 1, 0, index)).toISOString(),
      duration: 10,
      data: { app: "durable-smoke", title: `Durable synthetic event ${index}` },
    }));
    for (let offset = 0; offset < events.length; offset += 16) {
      const batch = events.slice(offset, offset + 16);
      const response = await post(`${bucket}/events`, { request_id: `smoke-${offset}`, events: batch });
      assert.equal(response.status, 200);
      const result = await response.json();
      assert.equal(result.durable, true);
      assert.equal(result.receipt.event_ids.length, batch.length);
    }
    assert.equal((await (await fetchPath(`${bucket}/events/count`, { headers })).json()).count, 105);
  } else {
    assert.equal(identity, null);
  }

  const patterns = JSON.parse(
    await readFile(
      new URL(
        "../../../webui/src/lib/navigation/ui-paths.json",
        import.meta.url,
      ),
      "utf8",
    ),
  );
  const parameters = {
    host: "fixture%2Dhost",
    period: "day",
    date: "2024-11-04",
    view: "summary",
    id: "fixture-window",
  };
  const routes = [
    "/",
    "/query/",
    ...patterns.map((p) => p.replace(/:(\w+)/g, (_, key) => parameters[key])),
  ];
  for (const route of routes) {
    const response = await fetchPath(route);
    assert.equal(response.status, 200, route);
    assert.match(response.headers.get("content-type"), /text\/html/, route);
    assert.match(await response.text(), /<html lang="ru">/, route);
  }

  for (const path of [
    "/not-a-route",
    "/api/0/info",
    "/api/v1/missing",
    "/api/v1/query/missing",
    "/200.html",
    "/missing.svg",
    "/_app/immutable/absent.js",
    "/buckets/id/extra",
    "/buckets/a%2Fb",
    "/buckets/a%5Cb",
    "/settings/unknown",
  ]) {
    await checkError(path, 404, "not_found");
  }
  const allow = await checkError("/query", 405, "method_not_allowed", {
    method: "POST",
  });
  assert.equal(allow.get("allow"), "GET, HEAD");
  await checkError("/api/v1/query", 405, "method_not_allowed");
  await checkError("/query", 403, "invalid_origin", {
    headers: { Origin: "http://example.invalid" },
  });

  const wrongHost = await new Promise((done, reject) => {
    const request = httpRequest(
      origin + "/query",
      { headers: { Host: "example.invalid" } },
      done,
    );
    request.setTimeout(5_000, () =>
      request.destroy(new Error("Host check timed out")),
    );
    request.on("error", reject);
    request.end();
  });
  assert.equal(wrongHost.statusCode, 400);
  wrongHost.resume();
  await once(wrongHost, "end");

  await checkRevalidation("/query", /text\/html/);
  await checkRevalidation("/favicon.svg", /image\/svg\+xml/);
  await checkRevalidation("/_app/version.json", /application\/json/);
  const version = await fetchPath("/_app/version.json");
  const versionBytes = Buffer.from(await version.arrayBuffer());
  const webuiVersion = JSON.parse(versionBytes.toString("utf8")).version;
  assert.ok(webuiVersion);
  assert.equal(engineInfo.embedded_webui, true);
  assert.equal(engineInfo.webui_build_id, webuiVersion);
  if (evidencePath && approvedManifest) {
    const evidenceBytes = await readFile(resolve(evidencePath));
    const evidence = JSON.parse(evidenceBytes.toString("utf8"));
    const manifest = approvedManifest;
    assert.equal(evidence.schema, 4);
    assert.equal(manifest.schema, 4);
    assert.deepEqual(Object.keys(evidence.locks).sort(), ["Cargo.lock", "webui/bun.lock"]);
    assert.equal(manifest.version, evidence.version);
    assert.equal(manifest.revision, evidence.revision);
    assert.equal(manifest.source_snapshot_sha256, evidence.source_snapshot_sha256);
    assert.match(evidence.native_graph_sha256, /^[0-9a-f]{64}$/);
    assert.equal(manifest.native_graph_sha256, evidence.native_graph_sha256);
    assert.equal(manifest.files["native-build-evidence.json"].sha256, digest(evidenceBytes));
    assert.deepEqual(manifest.webui, evidence.webui);
    const productVersion = evidence.version.replace(/^v/, "");
    assert.equal(engineInfo.product_version, productVersion);
    assert.equal(webuiVersion, `aw-native:${productVersion}:${evidence.revision}:${evidence.source_snapshot_sha256}`);
    assert.equal(evidence.webui.build_id, webuiVersion);
    assert.equal(evidence.webui.version_manifest_sha256, digest(versionBytes));
    assert.deepEqual(versionBytes, Buffer.from(evidence.webui.version_manifest, "utf8"));
    console.log("Release identity: HTTP info, embedded manifest bytes, approved evidence and verified-manifest metadata agree");
  }
  console.log(
    `HTTP smoke: ${routes.length} UI routes, v1, cache validators, HEAD, routing failures and Host/Origin checks`,
  );

  browser = await chromium.launch({
    executablePath: AW_CHROMIUM,
    headless: true,
    timeout: 15_000,
  });
  page = await browser.newPage({
    viewport: { width: 1280, height: 900 },
  });
  page.setDefaultTimeout(10_000);
  const pageErrors = [];
  const assets = new Set();
  page.on("pageerror", (error) => pageErrors.push(error.message));
  page.on("response", (response) => {
    const url = new URL(response.url());
    if (
      url.origin === origin &&
      url.pathname.startsWith("/_app/immutable/") &&
      response.ok()
    ) {
      assets.add(url.pathname);
    }
  });
  assert.equal((await page.goto(origin + "/query")).status(), 200);
  await page.getByRole("heading", { name: "Query Explorer" }).waitFor();
  assert.equal((await page.reload()).status(), 200);
  await page.getByRole("heading", { name: "Query Explorer" }).waitFor();
  const execute = page.getByRole("button", { name: "Выполнить", exact: true });
  const preview = page.locator('pre:not([aria-hidden="true"])');
  const timeperiods = ["2025-01-01T00:00:00.000Z/2025-01-01T23:59:59.999999999Z"];
  const code = [
    'events = query_bucket("aw-engine.synthetic");',
    "RETURN = events;",
  ];
  if (durable) {
    const query = page.getByRole("textbox", { name: "Query DSL" });
    await page.getByLabel("Начало (UTC)").fill("2025-01-01");
    await page.getByLabel("Конец включительно (UTC)").fill("2025-01-01");
    async function runQuery(lines, status) {
      await query.fill(lines.join("\n"));
      const [info, result] = await Promise.all([
        page.waitForResponse(origin + "/api/v1/info"),
        page.waitForResponse(origin + boundApi + "/query"),
        execute.click(),
      ]);
      assert.equal(info.status(), 200);
      assert.equal((await info.json()).profile_id, identity);
      assert.equal(result.status(), status);
      assert.equal(result.request().method(), "POST");
      assert.equal(result.request().headers()["x-aw-profile-id"], identity);
      assert.deepEqual(result.request().postDataJSON(), { timeperiods, query: lines });
      return result.json();
    }
    const { results } = await runQuery(code, 200);
    assert.equal(results[0].length, 105);
    assert.ok(results[0].every((event) => event.data.app === "durable-smoke"));
    await preview.waitFor();
    assert.deepEqual(JSON.parse(await preview.textContent()), results);
    if (screenshot) await page.screenshot({ path: screenshot, fullPage: true });

    const invalid = await runQuery([")"], 422);
    assert.equal(invalid.error.code, "invalid_query");
    await page.getByRole("alert").filter({ hasText: "invalid_query" }).waitFor();
  } else {
    // У synthetic нет привязки к профилю. В UI проверяем отказ, а сам DSL через API.
    await page.getByRole("alert").filter({ hasText: "Query Explorer недоступен в режиме synthetic" }).waitFor();
    assert.ok(await execute.isDisabled());
    if (screenshot) await page.screenshot({ path: screenshot, fullPage: true });
    const queryRequest = (query) => ({
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ timeperiods, query }),
    });
    const response = await fetchPath("/api/v1/query", queryRequest(code));
    assert.equal(response.status, 200);
    const { results } = await response.json();
    assert.deepEqual(results[0].map((event) => event.data.app).sort(), [
      "synthetic-browser",
      "synthetic-editor",
    ]);
    await checkError("/api/v1/query", 422, "invalid_query", queryRequest([")"]));
  }
  assert.equal(await preview.count(), 0);
  assert.deepEqual(pageErrors, []);

  if (durable) {
    for (const route of ["/timeline?date=2025-01-01", "/activity/@all/day/2025-01-01/view/summary"]) {
      const cursorRequest = page.waitForResponse((response) => {
        const url = new URL(response.url());
        return url.origin === origin && url.pathname === `${boundApi}/buckets/aw-engine.synthetic/events` &&
          url.searchParams.has("cursor");
      });
      assert.equal((await page.goto(origin + route)).status(), 200);
      const cursorPage = await cursorRequest;
      assert.equal(cursorPage.status(), 200);
      assert.equal(cursorPage.request().headers()["x-aw-profile-id"], identity);
      await page.getByText("105 интервалов · UTC", { exact: true }).waitFor();
      await page.getByText("Durable synthetic event 0", { exact: true }).first().waitFor();
      assert.deepEqual(pageErrors, []);
    }
    console.log("Durable Activity/Timeline: 105 persisted synthetic events, both cursor pages, visible table and aggregates");
    assert.equal((await page.goto(origin + "/settings/appearance")).status(), 200);
    await page.getByText("Сохранённая тема: не задана.", { exact: true }).waitFor();
    await page.locator('input[name="workspace-theme"][value="dark"]').check();
    await page.getByRole("button", { name: "Сохранить в профиле" }).click();
    await page.getByText("Сохранение подтверждено.", { exact: true }).waitFor();
    await page.getByText("Сохранённая тема: Тёмная.", { exact: true }).waitFor();
    assert.equal((await page.reload()).status(), 200);
    await page.getByText("Сохранённая тема: Тёмная.", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Удалить настройку профиля" }).click();
    await page.getByText("Удаление подтверждено.", { exact: true }).waitFor();
    await page.getByText("Сохранённая тема: не задана.", { exact: true }).waitFor();
    assert.deepEqual(pageErrors, []);
    console.log("Durable appearance: explicit save, reload/readback and delete");
    assert.equal((await page.goto(origin + "/settings/notifications")).status(), 200);
    await page.getByText("Уведомления: выключены.", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Разрешить уведомления" }).click();
    await page.getByText("Уведомления: разрешены.", { exact: true }).waitFor();
    await page.reload();
    await page.getByText("Уведомления: разрешены.", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Выключить уведомления" }).click();
    await page.getByText("Уведомления: выключены.", { exact: true }).waitFor();
    console.log("Durable notification setting: default off, explicit enable, reload, disable");
    const productVersion = engineInfo.product_version;
    assert.ok(productVersion);
    await page.addInitScript(({ profileId, version }) => {
      Object.defineProperty(globalThis, "__AW_NATIVE_PROFILE_ID", { value: profileId });
      Object.defineProperty(globalThis, "__AW_NATIVE_PRODUCT_VERSION", { value: version });
    }, { profileId: identity, version: productVersion });
    const bound = page.waitForResponse((response) => response.url().startsWith(origin + "/api/v1/version-bound/buckets") && response.request().headers()["x-aw-profile-id"] === identity && response.request().headers()["x-aw-product-version"] === productVersion);
    assert.equal((await page.goto(origin + "/timeline?date=2025-01-01")).status(), 200);
    const boundResponse = await bound;
    assert.equal(boundResponse.status(), 200);
    assert.equal(boundResponse.headers()["x-aw-product-version"], productVersion);
    await page.getByText("105 интервалов · UTC", { exact: true }).waitFor();
    assert.deepEqual(pageErrors, []);
    console.log("Desktop profile-binding script: browser requests use pinned v1 routes");
  }

  for (const [extension, mime] of [
    [".js", /javascript/],
    [".css", /text\/css/],
  ]) {
    const path = [...assets].find((asset) => asset.endsWith(extension));
    assert.ok(path, `Browser loaded a real ${extension} asset`);
    const response = await fetchPath(path);
    assert.equal(response.status, 200);
    assert.match(response.headers.get("content-type"), mime);
    assert.match(
      response.headers.get("cache-control"),
      /max-age=31536000, immutable/,
    );
    await response.arrayBuffer();
  }
  console.log(
    `Chromium ${browser.version()}: direct /query and reload, ${durable
      ? "profile-bound events and invalid DSL feedback in UI"
      : "synthetic UI disabled, events and invalid DSL checked via HTTP"}`,
  );
} catch (error) {
  if (page && !page.isClosed()) {
    console.error(
      "Chromium alerts:",
      await page.getByRole("alert").allTextContents(),
    );
  }
  throw error;
} finally {
  try {
    await browser?.close();
  } finally {
    if (server.pid && server.exitCode === null && server.signalCode === null) {
      const exited = once(server, "exit");
      server.kill("SIGINT");
      const deadline = setTimeout(() => server.kill("SIGKILL"), 5_000);
      try {
        await exited;
      } finally {
        clearTimeout(deadline);
      }
    }
    if (serverLog) console.log(serverLog.trim());
    await rm(profile, { recursive: true, force: true });
  }
}
