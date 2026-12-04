import { api, apiResource } from "./api";

export const attachmentTypes = ".pdf,.doc,.docx,.md,.txt,.csv,.png,.jpg,.jpeg,.webp";

export type AttachmentFile = { id: string; filename: string };
export type UploadedAttachment = AttachmentFile & { status: string; error?: string };

export function attachmentDownloadUrl(id: string) {
  return apiResource("/api/documents/" + encodeURIComponent(id) + "/file");
}

export function uploadAttachment(file: File, signal?: AbortSignal) {
  const body = new FormData();
  body.append("file", file);
  return api<UploadedAttachment>("/attachments", { method: "POST", body, signal });
}

export function getAttachment(id: string, signal?: AbortSignal) {
  return api<UploadedAttachment>("/documents/" + encodeURIComponent(id), { signal });
}
