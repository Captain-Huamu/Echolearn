/** 健康检查 API。 */

import { request } from "./client";

export interface HealthResponse {
  status: string;
  version: string;
}

/** 检查后端是否就绪。 */
export function fetchHealth(): Promise<HealthResponse> {
  return request<HealthResponse>("/health");
}
