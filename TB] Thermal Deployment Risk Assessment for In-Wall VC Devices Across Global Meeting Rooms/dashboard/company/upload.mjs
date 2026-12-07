import { createReadStream } from "node:fs";
import { open, readFile, stat, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

const [claspRoot] = process.argv.slice(2);
if (!claspRoot) throw new Error("Pass the installed @google/clasp package directory.");
const folder = resolve(".thermal-local/company-apps-script");
const filePath = join(folder, "telemetry.pack");
const script = JSON.parse(await readFile(join(folder, ".clasp.json"), "utf8"));
if (!script.scriptId) throw new Error("The release is not linked to its company Apps Script project.");

const authPath = pathToFileURL(join(claspRoot, "build/src/auth/auth.js"));
const { initAuth, getUserInfo } = await import(authPath);
const { credentials } = await initAuth({});
if (!credentials) throw new Error("No active clasp credentials.");
const user = await getUserInfo(credentials);
if (!user?.email?.toLowerCase().endsWith("@logitech.com")) throw new Error("Select the Logitech Workspace account.");

async function drive(url, options = {}) {
  const { token } = await credentials.getAccessToken();
  if (!token) throw new Error("Google Workspace authorization is unavailable.");
  return fetch(url, {
    ...options,
    headers: { ...options.headers, Authorization: "Bearer " + token },
    signal: AbortSignal.timeout(60_000),
  });
}

async function expect(response, status) {
  if (!status.includes(response.status)) {
    let reason;
    try { reason = (await response.json()).error?.status; } catch {}
    throw new Error("Google Drive HTTP " + response.status + (reason ? " " + reason : ""));
  }
  return response;
}

const md5 = createHash("md5");
for await (const chunk of createReadStream(filePath)) md5.update(chunk);
const checksum = md5.digest("hex");
const { size } = await stat(filePath);
const name = "Meeting Room Thermal Deployment Risk telemetry.pack";
const fields = "id,size,md5Checksum,permissions(type,role)";
const driveBase = "https://www.googleapis.com/drive/v3/files";
const lookup = new URL(driveBase);
lookup.searchParams.set("q", "trashed=false and appProperties has { key='thermalProject' and value='" + script.scriptId + "' }");
lookup.searchParams.set("fields", "files(" + fields + ")");
const existing = await (await expect(await drive(lookup), [200])).json();
let file = existing.files.find(candidate => candidate.md5Checksum === checksum);

if (!file) {
  const uploadUrl = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=" + encodeURIComponent(fields);
  const init = await expect(await drive(uploadUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Upload-Content-Type": "application/octet-stream",
      "X-Upload-Content-Length": String(size) },
    body: JSON.stringify({ name, mimeType: "application/octet-stream", appProperties: { thermalProject: script.scriptId } }),
  }), [200]);
  const session = init.headers.get("location");
  if (!session || new URL(session).origin !== "https://www.googleapis.com") throw new Error("Unexpected upload destination.");
  const block = Buffer.alloc(8 * 1024 * 1024);
  const handle = await open(filePath, "r");
  const offsetOf = response => Number(response.headers.get("range")?.split("-").at(-1) ?? -1) + 1;
  try {
    let offset = 0, retries = 0, lastProgress = -1;
    while (offset < size) {
      const length = Math.min(block.length, size - offset);
      const { bytesRead } = await handle.read(block, 0, length, offset);
      if (bytesRead !== length) throw new Error("Short local read.");
      let uploaded;
      try {
        uploaded = await drive(session, {
          method: "PUT", headers: { "Content-Range": "bytes " + offset + "-" + (offset + length - 1) + "/" + size,
            "Content-Length": String(length) },
          body: block.subarray(0, length),
        });
      } catch (error) {
        if (++retries > 3) throw error;
      }
      if (!uploaded || [429, 500, 502, 503, 504].includes(uploaded.status)) {
        if (++retries > 3) throw new Error("Google Drive upload stalled.");
        await new Promise(resolve => setTimeout(resolve, 500 * retries));
        uploaded = await drive(session, { method: "PUT",
          headers: {"Content-Range": "bytes */" + size, "Content-Length": "0" } });
      }
      await expect(uploaded, [200, 201, 308]);
      if (uploaded.status !== 308) { file = await uploaded.json(); break; }
      const next = offsetOf(uploaded);
      if (next > offset) retries = 0;
      else if (++retries > 3) throw new Error("The resumable upload did not advance.");
      offset = next;
      const progress = Math.floor(offset * 4 / size);
      if (progress > lastProgress) {
        lastProgress = progress;
        console.log("Upload progress: " + Math.round(offset * 100 / size) + "%");
      }
    }
  } finally {
    await handle.close();
  }
}

if (!file?.id || Number(file.size) !== size || file.md5Checksum !== checksum) throw new Error("Remote snapshot does not match the local build.");
if (!file.permissions?.length || file.permissions.some(permission => permission.role !== "owner")) {
  throw new Error("The telemetry file is missing the expected owner-only Drive access.");
}
const check = await expect(await drive(driveBase + "/" + encodeURIComponent(file.id) + "?alt=media", {
  headers: { Range: "bytes=0-15" },
}), [206]);
if ((await check.arrayBuffer()).byteLength !== 16) throw new Error("Company snapshot did not serve the expected range.");
await writeFile(join(folder, "Config.gs"), "const PACK_FILE_ID = " + JSON.stringify(file.id) + ";\n");
console.log("Verified private company snapshot, checksum, and HTTP range read.");
