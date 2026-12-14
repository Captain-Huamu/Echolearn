/** 设置 API。 */

import { request } from "./client";

export interface SettingsResponse {
  values: Record<string, string>;
  schema: Record<string, { section: string; label: string }>;
  asr_providers: { name: string; label: string }[];
}

export function fetchSettings(): Promise<SettingsResponse> {
  return request<SettingsResponse>("/settings");
}

export function updateSettings(values: Record<string, string>): Promise<{ values: Record<string, string> }> {
  return request("/settings", { method: "PUT", body: JSON.stringify({ values }) });
}

