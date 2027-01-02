(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  }
  if (root) {
    root.VNExtractUpload = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const DEFAULT_MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024;
  const DEFAULT_MAX_BATCH_FILES = 50;
  const VIRTUAL_FOLDER_IDS = new Set(['', 'all', 'gtgt', 'excel', 'review']);

  function normalizeFolderId(folderId) {
    if (folderId === null || folderId === undefined) return null;
    const s = String(folderId).trim();
    if (VIRTUAL_FOLDER_IDS.has(s)) return null;
    return s;
  }

  async function computeFileSha256Hex(file, cryptoImpl) {
    const c = cryptoImpl || (typeof globalThis !== 'undefined' ? globalThis.crypto : null);
    if (!c || !c.subtle || typeof c.subtle.digest !== 'function') {
      throw new Error('Trình duyệt không hỗ trợ Web Crypto SHA-256 cho chế độ Direct Upload.');
    }
    let buffer;
    if (file && typeof file.arrayBuffer === 'function') {
      buffer = await file.arrayBuffer();
    } else if (file instanceof Uint8Array || ArrayBuffer.isView(file)) {
      buffer = file.buffer.slice(file.byteOffset, file.byteOffset + file.byteLength);
    } else {
      throw new Error('Không thể đọc nội dung tệp để tính mã băm SHA-256.');
    }
    const digest = await c.subtle.digest('SHA-256', buffer);
    const bytes = new Uint8Array(digest);
    return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  }

  async function getUploadConfig(workspaceId, fetchImpl) {
    const f = fetchImpl || (typeof globalThis !== 'undefined' ? globalThis.fetch : null);
    const fallback = {
      mode: 'multipart',
      max_file_size_bytes: DEFAULT_MAX_FILE_SIZE_BYTES,
      max_batch_files: DEFAULT_MAX_BATCH_FILES,
    };
    if (typeof f !== 'function') return fallback;
    try {
      const res = await f(`/api/v1/workspaces/${workspaceId}/documents/upload-config`);
      if (!res || !res.ok) return fallback;
      const json = await res.json();
      if (json && json.success && json.data) {
        return {
          mode: json.data.mode || 'multipart',
          max_file_size_bytes: Number(json.data.max_file_size_bytes) || DEFAULT_MAX_FILE_SIZE_BYTES,
          max_batch_files: Number(json.data.max_batch_files) || DEFAULT_MAX_BATCH_FILES,
        };
      }
      return fallback;
    } catch (_err) {
      return fallback;
    }
  }

  async function uploadFiles(options) {
    const {
      workspaceId,
      files,
      folderId = null,
      categoryHint = 'auto',
      autoExtract = true,
      concurrency = 4,
      onProgress = null,
      fetchImpl = null,
      cryptoImpl = null,
    } = options || {};

    const f = fetchImpl || (typeof globalThis !== 'undefined' ? globalThis.fetch : null);
    const c = cryptoImpl || (typeof globalThis !== 'undefined' ? globalThis.crypto : null);
    if (!workspaceId) {
      throw new Error('Thiếu workspaceId khi tải tệp.');
    }
    const fileList = Array.from(files || []).filter(Boolean);
    if (fileList.length === 0) {
      throw new Error('Chưa chọn tệp tải lên.');
    }
    if (typeof f !== 'function') {
      throw new Error('Fetch API không khả dụng.');
    }

    const config = await getUploadConfig(workspaceId, f);
    const maxBatch = Number(config.max_batch_files) || DEFAULT_MAX_BATCH_FILES;
    const maxBytes = Number(config.max_file_size_bytes) || DEFAULT_MAX_FILE_SIZE_BYTES;
    if (fileList.length > maxBatch) {
      throw new Error(`Vượt quá giới hạn: Tối đa ${maxBatch} tệp trong một lần tải.`);
    }

    const cleanFolderId = normalizeFolderId(folderId);
    const useDirectSigned = config.mode === 'direct_signed' && Boolean(c && c.subtle && typeof c.subtle.digest === 'function');

    if (!useDirectSigned) {
      const formData = new FormData();
      if (cleanFolderId) formData.append('folder_id', cleanFolderId);
      formData.append('auto_extract', autoExtract ? 'true' : 'false');
      formData.append('category_hint', categoryHint || 'auto');
      for (let i = 0; i < fileList.length; i++) {
        formData.append('files', fileList[i]);
      }
      if (typeof onProgress === 'function') {
        onProgress({ stage: 'uploading', index: 0, total: fileList.length, filename: fileList[0].name });
      }
      const res = await f(`/api/v1/workspaces/${workspaceId}/documents/upload`, {
        method: 'POST',
        body: formData,
      });
      const json = await res.json();
      if (!res.ok || !json || !json.success) {
        const msg = (json && json.error && json.error.message) || 'Tải lên thất bại.';
        throw new Error(msg);
      }
      return json;
    }

    // Pre-validate every file synchronously so invalid batches fail fast before any PUT.
    for (let i = 0; i < fileList.length; i++) {
      const file = fileList[i];
      if (!file.size || file.size <= 0) {
        throw new Error(`Tệp '${file.name}' rỗng (0 bytes).`);
      }
      if (file.size > maxBytes) {
        const maxMb = Math.round(maxBytes / (1024 * 1024));
        throw new Error(`Tệp '${file.name}' vượt quá giới hạn tối đa ${maxMb} MB.`);
      }
    }

    const uploadedSlots = new Array(fileList.length).fill(null);
    const workerCount = Math.max(1, Math.min(Number(concurrency) || 4, fileList.length));
    let cursor = 0;
    let firstError = null;

    async function _worker() {
      while (true) {
        if (firstError) return;
        const i = cursor++;
        if (i >= fileList.length) return;
        const file = fileList[i];
        try {
          if (typeof onProgress === 'function') {
            onProgress({ stage: 'hashing', index: i, total: fileList.length, filename: file.name });
          }
          const sha256 = await computeFileSha256Hex(file, c);

          const urlRes = await f(`/api/v1/workspaces/${workspaceId}/documents/upload-url`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              filename: file.name,
              size_bytes: file.size,
              sha256,
            }),
          });
          const urlJson = await urlRes.json();
          if (!urlRes.ok || !urlJson || !urlJson.success || !urlJson.data) {
            throw new Error((urlJson && urlJson.error && urlJson.error.message) || 'Không thể xin đường dẫn tải thẳng.');
          }

          const urlData = urlJson.data;
          if (urlData.mode === 'direct_signed' && !urlData.already_uploaded) {
            if (typeof onProgress === 'function') {
              onProgress({ stage: 'direct_put', index: i, total: fileList.length, filename: file.name });
            }
            const putRes = await f(urlData.signed_url, {
              method: 'PUT',
              headers: { 'Content-Type': file.type || 'application/octet-stream' },
              body: file,
            });
            if (!putRes || !putRes.ok) {
              throw new Error(`Tải tệp '${file.name}' lên Supabase Storage thất bại (HTTP ${putRes ? putRes.status : 'unknown'}).`);
            }
          }

          if (typeof onProgress === 'function') {
            onProgress({ stage: 'verifying', index: i, total: fileList.length, filename: file.name });
          }
          const completeRes = await f(`/api/v1/workspaces/${workspaceId}/documents/upload-complete`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              filename: file.name,
              sha256,
              storage_uri: urlData.storage_uri,
              folder_id: cleanFolderId,
              category_hint: categoryHint || 'auto',
              auto_extract: Boolean(autoExtract),
            }),
          });
          const completeJson = await completeRes.json();
          if (!completeRes.ok || !completeJson || !completeJson.success || !completeJson.data) {
            throw new Error((completeJson && completeJson.error && completeJson.error.message) || `Xác thực tệp '${file.name}' thất bại.`);
          }

          const docRow = completeJson.data.document || (completeJson.data.documents && completeJson.data.documents[0]);
          if (docRow) uploadedSlots[i] = docRow;
        } catch (err) {
          if (!firstError) firstError = err;
          return;
        }
      }
    }

    await Promise.all(Array.from({ length: workerCount }, () => _worker()));
    if (firstError) throw firstError;

    const uploadedDocs = uploadedSlots.filter(Boolean);
    return {
      success: true,
      data: {
        uploaded_count: uploadedDocs.length,
        documents: uploadedDocs,
        mode: 'direct_signed',
      },
      error: null,
    };
  }

  async function uploadZipArchive(options) {
    const {
      workspaceId,
      zipFile,
      folderId = null,
      categoryHint = 'auto',
      autoExtract = true,
      onProgress = null,
      fetchImpl = null,
      cryptoImpl = null,
    } = options || {};
    const resolvedZipFile = zipFile || (options && options.file) || null;

    const f = fetchImpl || (typeof globalThis !== 'undefined' ? globalThis.fetch : null);
    const c = cryptoImpl || (typeof globalThis !== 'undefined' ? globalThis.crypto : null);
    if (!workspaceId) {
      throw new Error('Thiếu workspaceId khi tải tệp ZIP.');
    }
    if (!resolvedZipFile) {
      throw new Error('Chưa chọn tệp ZIP.');
    }
    if (typeof f !== 'function') {
      throw new Error('Fetch API không khả dụng.');
    }

    const config = await getUploadConfig(workspaceId, f);
    const maxBytes = Number(config.max_file_size_bytes) || DEFAULT_MAX_FILE_SIZE_BYTES;
    if (!resolvedZipFile.size || resolvedZipFile.size <= 0) {
      throw new Error(`Tệp '${resolvedZipFile.name}' rỗng (0 bytes).`);
    }
    if (resolvedZipFile.size > maxBytes) {
      const maxMb = Math.round(maxBytes / (1024 * 1024));
      throw new Error(`Tệp ZIP vượt quá giới hạn tối đa ${maxMb} MB.`);
    }

    const cleanFolderId = normalizeFolderId(folderId);
    const useDirectSigned = config.mode === 'direct_signed' && Boolean(c && c.subtle && typeof c.subtle.digest === 'function');

    if (!useDirectSigned) {
      const formData = new FormData();
      formData.append('file', resolvedZipFile);
      if (cleanFolderId) formData.append('folder_id', cleanFolderId);
      formData.append('category_hint', categoryHint || 'auto');
      formData.append('auto_extract', autoExtract ? 'true' : 'false');
      if (typeof onProgress === 'function') {
        onProgress({ stage: 'uploading_zip', filename: resolvedZipFile.name });
      }
      const parseJsonSafe = async (response, fallbackMsg) => {
        if (typeof response.text === 'function') {
          const rawText = await response.text();
          if (!rawText) {
            if (response.status === 504) {
              throw new Error('Máy chủ hết thời gian chờ (HTTP 504) khi giải nén gói ZIP. Vui lòng tải lại trang để kiểm tra chứng từ đã được lưu.');
            }
            return null;
          }
          try {
            return JSON.parse(rawText);
          } catch (_e) {
            if (response.status === 504) {
              throw new Error('Máy chủ hết thời gian chờ (HTTP 504) khi giải nén gói ZIP. Vui lòng tải lại trang để kiểm tra chứng từ đã được lưu.');
            }
            throw new Error(fallbackMsg || `Phản hồi không hợp lệ từ máy chủ (HTTP ${response.status || 'unknown'}).`);
          }
        }
        return response.json();
      };

      const res = await f(`/api/v1/workspaces/${workspaceId}/documents/upload-zip`, {
        method: 'POST',
        body: formData,
      });
      const json = await parseJsonSafe(res, 'Tải tệp ZIP thất bại.');
      if (!res.ok || !json || !json.success) {
        if (res.status === 504) {
          throw new Error('Máy chủ hết thời gian chờ (HTTP 504) khi giải nén gói ZIP. Vui lòng tải lại trang để kiểm tra chứng từ đã được lưu.');
        }
        throw new Error((json && json.error && json.error.message) || 'Tải tệp ZIP thất bại.');
      }
      return json;
    }

    const parseJsonSafe = async (response, fallbackMsg) => {
      if (typeof response.text === 'function') {
        const rawText = await response.text();
        if (!rawText) {
          if (response.status === 504) {
            throw new Error('Máy chủ hết thời gian chờ (HTTP 504) khi giải nén gói ZIP. Vui lòng tải lại trang để kiểm tra chứng từ đã được lưu.');
          }
          return null;
        }
        try {
          return JSON.parse(rawText);
        } catch (_e) {
          if (response.status === 504) {
            throw new Error('Máy chủ hết thời gian chờ (HTTP 504) khi giải nén gói ZIP. Vui lòng tải lại trang để kiểm tra chứng từ đã được lưu.');
          }
          throw new Error(fallbackMsg || `Phản hồi không hợp lệ từ máy chủ (HTTP ${response.status || 'unknown'}).`);
        }
      }
      return response.json();
    };

    if (typeof onProgress === 'function') {
      onProgress({ stage: 'hashing_zip', filename: resolvedZipFile.name });
    }
    const sha256 = await computeFileSha256Hex(resolvedZipFile, c);

    const urlRes = await f(`/api/v1/workspaces/${workspaceId}/documents/upload-url`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        filename: resolvedZipFile.name,
        size_bytes: resolvedZipFile.size,
        sha256,
        purpose: 'zip_batch',
      }),
    });
    const urlJson = await parseJsonSafe(urlRes, 'Không thể xin đường dẫn tải ZIP thẳng.');
    if (!urlRes.ok || !urlJson || !urlJson.success || !urlJson.data) {
      throw new Error((urlJson && urlJson.error && urlJson.error.message) || 'Không thể xin đường dẫn tải ZIP thẳng.');
    }

    const urlData = urlJson.data;
    if (typeof onProgress === 'function') {
      onProgress({ stage: 'direct_put_zip', filename: resolvedZipFile.name });
    }
    const putRes = await f(urlData.signed_url, {
      method: 'PUT',
      headers: { 'Content-Type': resolvedZipFile.type || 'application/zip' },
      body: resolvedZipFile,
    });
    if (!putRes || !putRes.ok) {
      throw new Error(`Tải tệp ZIP lên Supabase Storage thất bại (HTTP ${putRes ? putRes.status : 'unknown'}).`);
    }

    if (typeof onProgress === 'function') {
      onProgress({ stage: 'unpacking_zip', filename: resolvedZipFile.name });
    }
    const unpackRes = await f(`/api/v1/workspaces/${workspaceId}/documents/upload-zip`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        filename: resolvedZipFile.name,
        sha256,
        storage_uri: urlData.storage_uri,
        folder_id: cleanFolderId,
        category_hint: categoryHint || 'auto',
        auto_extract: Boolean(autoExtract),
      }),
    });
    const unpackJson = await parseJsonSafe(unpackRes, 'Giải nén và xử lý tệp ZIP thất bại.');
    if (!unpackRes.ok || !unpackJson || !unpackJson.success) {
      if (unpackRes.status === 504) {
        throw new Error('Máy chủ hết thời gian chờ (HTTP 504) khi giải nén gói ZIP. Vui lòng tải lại trang để kiểm tra chứng từ đã được lưu.');
      }
      throw new Error((unpackJson && unpackJson.error && unpackJson.error.message) || 'Giải nén và xử lý tệp ZIP thất bại.');
    }
    return unpackJson;
  }

  return {
    computeFileSha256Hex,
    getUploadConfig,
    normalizeFolderId,
    uploadFiles,
    uploadZipArchive,
  };
});