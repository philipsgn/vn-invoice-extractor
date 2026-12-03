import test from "node:test";
import assert from "node:assert/strict";
import crypto from "node:crypto";
import path from "node:path";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const REPO_ROOT = path.resolve(import.meta.dirname, "..", "..");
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