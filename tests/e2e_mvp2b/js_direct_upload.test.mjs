import test from "node:test";
import assert from "node:assert/strict";
import crypto from "node:crypto";
import path from "node:path";
import fs from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const REPO_ROOT = path.resolve(import.meta.dirname, "..", "..");
const EXPLORER_TEMPLATE = path.join(REPO_ROOT, "inference", "web_app", "templates", "workspaces", "explorer.html");
const EXPLORER_JS = path.join(REPO_ROOT, "inference", "web_app", "static", "js", "explorer.js");
const DIRECT_UPLOAD_JS = path.join(
  REPO_ROOT,
  "inference",
  "web_app",
  "static",
  "js",
  "direct_upload.js"
);

const VNExtractUpload = require(DIRECT_UPLOAD_JS);

function makeFakeFile(name, content, type = "application/pdf") {
  const bytes = Buffer.from(content, "utf8");
  return {
    name,
    size: bytes.length,
    type,
    async arrayBuffer() {
      return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
    },
  };
}

function makeJsonResponse(payload, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    async json() {
      return payload;
    },
  };
}

test("JS-UPL-01: computeFileSha256Hex matches native SHA-256 digest", async () => {
  const raw = "VNExtract Direct Signed Upload Content";
  const file = makeFakeFile("inv.pdf", raw);
  const actual = await VNExtractUpload.computeFileSha256Hex(file, globalThis.crypto);
  const expected = crypto.createHash("sha256").update(raw, "utf8").digest("hex");
  assert.equal(actual, expected);
  assert.equal(actual.length, 64);
});

test("JS-UPL-02: direct_signed 3-step upload flow posts SHA-256, PUTs signed URL, and verifies completion", async () => {
  const calls = [];
  const file = makeFakeFile("hoa_don.pdf", "%PDF-1.4\nSample Invoice", "application/pdf");
  const expectedSha = crypto.createHash("sha256").update("%PDF-1.4\nSample Invoice", "utf8").digest("hex");
  const storageUri = `supabase://vnextract-docs/ws_1/${expectedSha.slice(0, 2)}/${expectedSha}.pdf`;

  const fakeFetch = async (url, opts = {}) => {
    calls.push({ url, method: opts.method || "GET", opts });
    if (url.endsWith("/documents/upload-config")) {
      return makeJsonResponse({
        success: true,
        data: { mode: "direct_signed", max_file_size_bytes: 25 * 1024 * 1024, max_batch_files: 50 },
      });
    }
    if (url.endsWith("/documents/upload-url")) {
      const body = JSON.parse(opts.body);
      assert.equal(body.filename, "hoa_don.pdf");
      assert.equal(body.sha256, expectedSha);
      return makeJsonResponse({
        success: true,
        data: {
          mode: "direct_signed",
          already_uploaded: false,
          signed_url: "https://proj.supabase.co/storage/v1/object/upload/sign/vnextract-docs/test?token=abc",
          storage_uri: storageUri,
        },
      });
    }
    if (url.startsWith("https://proj.supabase.co/storage/v1/object/upload/sign/")) {
      assert.equal(opts.method, "PUT");
      return { ok: true, status: 200 };
    }
    if (url.endsWith("/documents/upload-complete")) {
      const body = JSON.parse(opts.body);
      assert.equal(body.storage_uri, storageUri);
      assert.equal(body.folder_id, null);
      assert.equal(body.category_hint, "gtgt");
      assert.equal(body.auto_extract, true);
      return makeJsonResponse({
        success: true,
        data: { document: { id: "doc_001", job_id: "job_001", file_path: storageUri } },
      }, 201);
    }
    throw new Error(`Unexpected fetch URL: ${url}`);
  };

  const progressStages = [];
  const res = await VNExtractUpload.uploadFiles({
    workspaceId: "ws_1",
    files: [file],
    folderId: "all",
    categoryHint: "gtgt",
    autoExtract: true,
    onProgress: (ev) => progressStages.push(ev.stage),
    fetchImpl: fakeFetch,
    cryptoImpl: globalThis.crypto,
  });

  assert.equal(res.success, true);
  assert.equal(res.data.mode, "direct_signed");
  assert.equal(res.data.uploaded_count, 1);
  assert.equal(res.data.documents[0].id, "doc_001");
  assert.deepEqual(progressStages, ["hashing", "direct_put", "verifying"]);
  assert.equal(calls.length, 4);
});

test("JS-UPL-03: dedup_hit skips PUT to signed URL while registering document", async () => {
  const calls = [];
  const file = makeFakeFile("dup.png", "PNG_BYTES", "image/png");
  const expectedSha = crypto.createHash("sha256").update("PNG_BYTES", "utf8").digest("hex");
  const storageUri = `supabase://vnextract-docs/ws_1/${expectedSha.slice(0, 2)}/${expectedSha}.png`;

  const fakeFetch = async (url, opts = {}) => {
    calls.push({ url, method: opts.method || "GET" });
    if (url.endsWith("/documents/upload-config")) {
      return makeJsonResponse({
        success: true,
        data: { mode: "direct_signed", max_file_size_bytes: 1024 * 1024, max_batch_files: 50 },
      });
    }
    if (url.endsWith("/documents/upload-url")) {
      return makeJsonResponse({
        success: true,
        data: { mode: "dedup_hit", already_uploaded: true, storage_uri: storageUri },
      });
    }
    if (url.endsWith("/documents/upload-complete")) {
      return makeJsonResponse({
        success: true,
        data: { document: { id: "doc_dup", is_duplicate: true } },
      }, 201);
    }
    throw new Error(`Should not call ${url}`);
  };

  const res = await VNExtractUpload.uploadFiles({
    workspaceId: "ws_1",
    files: [file],
    fetchImpl: fakeFetch,
    cryptoImpl: globalThis.crypto,
  });

  assert.equal(res.data.uploaded_count, 1);
  assert.equal(calls.some((c) => c.method === "PUT"), false);
  assert.equal(calls.length, 3);
});

test("JS-UPL-04: multipart fallback mode and client-side batch/size guards", async () => {
  const origFormData = globalThis.FormData;
  globalThis.FormData = class FakeFormData {
    constructor() { this.entries = []; }
    append(k, v) { this.entries.push([k, v]); }
  };

  try {
    const file = makeFakeFile("local.pdf", "%PDF-local");
    let postedUrl = null;
    const fakeFetch = async (url, opts = {}) => {
      if (url.endsWith("/documents/upload-config")) {
        return makeJsonResponse({ success: true, data: { mode: "multipart", max_file_size_bytes: 100, max_batch_files: 2 } });
      }
      if (url.endsWith("/documents/upload")) {
        postedUrl = url;
        assert.equal(opts.method, "POST");
        assert.ok(opts.body.entries.some(([k]) => k === "files"));
        return makeJsonResponse({ success: true, data: { uploaded_count: 1, documents: [{ id: "doc_loc" }] } }, 201);
      }
      throw new Error(`Unexpected ${url}`);
    };

    const res = await VNExtractUpload.uploadFiles({
      workspaceId: "ws_local",
      files: [file],
      folderId: "fld_1",
      fetchImpl: fakeFetch,
      cryptoImpl: globalThis.crypto,
    });
    assert.equal(res.data.uploaded_count, 1);
    assert.equal(postedUrl, "/api/v1/workspaces/ws_local/documents/upload");

    await assert.rejects(
      () => VNExtractUpload.uploadFiles({
        workspaceId: "ws_local",
        files: [file, file, file],
        fetchImpl: fakeFetch,
        cryptoImpl: globalThis.crypto,
      }),
      /Tối đa 2 tệp/
    );
  } finally {
    globalThis.FormData = origFormData;
  }
});

test("JS-UPL-05: uploadZipArchive uses direct_signed zip_batch flow and multipart fallback", async () => {
  const zipFile = makeFakeFile("batch.zip", "PK\x03\x04FAKEZIP", "application/zip");
  const expectedSha = crypto.createHash("sha256").update("PK\x03\x04FAKEZIP", "utf8").digest("hex");
  const storageUri = `supabase://vnextract-docs/ws_zip/${expectedSha.slice(0, 2)}/${expectedSha}.zip`;
  const calls = [];
  const stages = [];

  const directFetch = async (url, opts = {}) => {
    calls.push({ url, method: opts.method || "GET", body: opts.body });
    if (url.endsWith("/documents/upload-config")) {
      return makeJsonResponse({ success: true, data: { mode: "direct_signed", max_file_size_bytes: 1024 * 1024, max_batch_files: 50 } });
    }
    if (url.endsWith("/documents/upload-url")) {
      const parsed = JSON.parse(opts.body);
      assert.equal(parsed.purpose, "zip_batch");
      return makeJsonResponse({ success: true, data: { mode: "direct_signed", signed_url: "https://supa.local/put-zip", storage_uri: storageUri } });
    }
    if (url === "https://supa.local/put-zip") {
      assert.equal(opts.method, "PUT");
      return makeJsonResponse({}, 200);
    }
    if (url.endsWith("/documents/upload-zip")) {
      const parsed = JSON.parse(opts.body);
      assert.equal(parsed.storage_uri, storageUri);
      assert.equal(parsed.sha256, expectedSha);
      return makeJsonResponse({ success: true, data: { uploaded_count: 5, fast_lane_done_count: 5 } }, 201);
    }
    throw new Error(`Unexpected ${url}`);
  };

  const res = await VNExtractUpload.uploadZipArchive({
    workspaceId: "ws_zip",
    zipFile,
    onProgress: (ev) => stages.push(ev.stage),
    fetchImpl: directFetch,
    cryptoImpl: globalThis.crypto,
  });
  assert.equal(res.data.uploaded_count, 5);
  assert.deepEqual(stages, ["hashing_zip", "direct_put_zip", "unpacking_zip"]);
  assert.equal(calls.length, 4);

  // Backward-compatible legacy option name still uploads the same ZIP bytes.
  const legacyCalls = [];
  const legacyFetch = async (url, opts = {}) => {
    legacyCalls.push({ url, method: opts.method || "GET", body: opts.body });
    if (url.endsWith("/documents/upload-config")) {
      return makeJsonResponse({ success: true, data: { mode: "direct_signed", max_file_size_bytes: 1024 * 1024, max_batch_files: 50 } });
    }
    if (url.endsWith("/documents/upload-url")) {
      return makeJsonResponse({ success: true, data: { mode: "direct_signed", signed_url: "https://supa.local/legacy-put", storage_uri: storageUri } });
    }
    if (url === "https://supa.local/legacy-put") {
      assert.equal(opts.body, zipFile);
      return makeJsonResponse({}, 200);
    }
    if (url.endsWith("/documents/upload-zip")) {
      return makeJsonResponse({ success: true, data: { uploaded_count: 1 } }, 201);
    }
    throw new Error(`Unexpected ${url}`);
  };
  const legacyRes = await VNExtractUpload.uploadZipArchive({ workspaceId: "ws_legacy", file: zipFile, fetchImpl: legacyFetch, cryptoImpl: globalThis.crypto });
  assert.equal(legacyRes.data.uploaded_count, 1);

  // Multipart fallback
  const origFormData = globalThis.FormData;
  globalThis.FormData = class FakeFormData {
    constructor() { this.entries = []; }
    append(k, v) { this.entries.push([k, v]); }
  };
  try {
    const mpFetch = async (url, opts = {}) => {
      if (url.endsWith("/documents/upload-config")) {
        return makeJsonResponse({ success: true, data: { mode: "multipart", max_file_size_bytes: 1024 * 1024, max_batch_files: 50 } });
      }
      if (url.endsWith("/documents/upload-zip")) {
        assert.ok(opts.body.entries.some(([k]) => k === "file"));
        return makeJsonResponse({ success: true, data: { uploaded_count: 2 } }, 201);
      }
      throw new Error(`Unexpected ${url}`);
    };
    const mpRes = await VNExtractUpload.uploadZipArchive({
      workspaceId: "ws_mp",
      zipFile,
      fetchImpl: mpFetch,
      cryptoImpl: globalThis.crypto,
    });
    assert.equal(mpRes.data.uploaded_count, 2);
  } finally {
    globalThis.FormData = origFormData;
  }
});

test("JS-UPL-06: uploadFiles runs bounded concurrency and preserves document ordering", async () => {
  const files = [
    makeFakeFile("a.xml", "<a/>", "text/xml"),
    makeFakeFile("b.xml", "<b/>", "text/xml"),
    makeFakeFile("c.xml", "<c/>", "text/xml"),
    makeFakeFile("d.xml", "<d/>", "text/xml"),
  ];
  let active = 0;
  let maxActive = 0;

  const fakeFetch = async (url, opts = {}) => {
    if (url.endsWith("/documents/upload-config")) {
      return makeJsonResponse({ success: true, data: { mode: "direct_signed", max_file_size_bytes: 1024 * 1024, max_batch_files: 50 } });
    }
    if (url.endsWith("/documents/upload-url")) {
      active += 1;
      maxActive = Math.max(maxActive, active);
      const parsed = JSON.parse(opts.body);
      const delay = parsed.filename === "a.xml" ? 25 : 5;
      await new Promise((r) => setTimeout(r, delay));
      active -= 1;
      return makeJsonResponse({
        success: true,
        data: { mode: "dedup_hit", already_uploaded: true, storage_uri: `supabase://b/ws/${parsed.filename}` },
      });
    }
    if (url.endsWith("/documents/upload-complete")) {
      const parsed = JSON.parse(opts.body);
      return makeJsonResponse({ success: true, data: { document: { id: `doc_${parsed.filename}` } } }, 201);
    }
    throw new Error(`Unexpected ${url}`);
  };

  const res = await VNExtractUpload.uploadFiles({
    workspaceId: "ws_c",
    files,
    concurrency: 2,
    fetchImpl: fakeFetch,
    cryptoImpl: globalThis.crypto,
  });

  assert.equal(res.data.uploaded_count, 4);
  assert.ok(maxActive >= 2 && maxActive <= 2, `Expected maxActive=2, got ${maxActive}`);
  assert.deepEqual(
    res.data.documents.map((d) => d.id),
    ["doc_a.xml", "doc_b.xml", "doc_c.xml", "doc_d.xml"]
  );
});

test("JS-UPL-09: explorer snapshots selected files before clearing input and uses zipFile option", () => {
  const template = fs.readFileSync(EXPLORER_TEMPLATE, "utf8");
  const explorer = fs.readFileSync(EXPLORER_JS, "utf8");
  const snapshot = template.indexOf("const fileArr = Array.from(event.target.files || []);");
  const reset = template.indexOf("event.target.value = '';", snapshot);
  const upload = template.indexOf("uploadFiles(fileArr);", reset);
  assert.ok(snapshot >= 0 && reset > snapshot && upload > reset);
  assert.match(template, /uploadZipArchive\(\{[\s\S]*?zipFile: zf,/);
  assert.match(explorer, /uploadZipArchive\(\{[\s\S]*?zipFile: zf,/);
});

test("JS-UPL-10: uploadZipArchive handles non-JSON HTTP 504 cleanly without SyntaxError", async () => {
  const zipFile = makeFakeFile("big.zip", "PK\x03\x04BIGZIP", "application/zip");
  const expectedSha = crypto.createHash("sha256").update("PK\x03\x04BIGZIP", "utf8").digest("hex");
  const storageUri = `supabase://vnextract-docs/ws_504/${expectedSha.slice(0, 2)}/${expectedSha}.zip`;
  const fakeFetch = async (url) => {
    if (url.endsWith("/documents/upload-config")) {
      return makeJsonResponse({ success: true, data: { mode: "direct_signed", max_file_size_bytes: 1024 * 1024, max_batch_files: 50 } });
    }
    if (url.endsWith("/documents/upload-url")) {
      return makeJsonResponse({ success: true, data: { mode: "direct_signed", signed_url: "https://supa.local/put", storage_uri: storageUri } });
    }
    if (url === "https://supa.local/put") {
      return makeJsonResponse({}, 200);
    }
    if (url.endsWith("/documents/upload-zip")) {
      return {
        ok: false,
        status: 504,
        text: async () => "<html><body>504 Gateway Timeout</body></html>",
        json: async () => { throw new SyntaxError("Unexpected token '<'"); },
      };
    }
    throw new Error(`Unexpected ${url}`);
  };
  await assert.rejects(
    () => VNExtractUpload.uploadZipArchive({
      workspaceId: "ws_504",
      zipFile,
      fetchImpl: fakeFetch,
      cryptoImpl: globalThis.crypto,
    }),
    /HTTP 504/
  );
});
