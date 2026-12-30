const AUTH_TOKEN_STORAGE_KEY = "cge.auth_token";
const ACTIVE_WORKSPACE_STORAGE_KEY = "cge.active_workspace_id";

export function getAuthToken(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  const token = window.localStorage.getItem(AUTH_TOKEN_STORAGE_KEY);
  return token && token.trim() ? token.trim() : null;
}

export function setAuthToken(token: string): void {
  if (typeof window === "undefined") {
    return;
  }
  window.localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
}

export function clearAuthToken(): void {
  if (typeof window === "undefined") {
    return;
  }
  window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
}

export function getSavedWorkspaceId(): string | null {
  if (typeof window === "undefined") {
    return null;
  }
  const saved = window.localStorage.getItem(ACTIVE_WORKSPACE_STORAGE_KEY);
  return saved && saved.trim() ? saved.trim() : null;
}

export function saveActiveWorkspaceId(workspaceId: string | null): void {
  if (typeof window === "undefined") {
    return;
  }
  if (workspaceId) {
    window.localStorage.setItem(ACTIVE_WORKSPACE_STORAGE_KEY, workspaceId);
  } else {
    window.localStorage.removeItem(ACTIVE_WORKSPACE_STORAGE_KEY);
  }
}

export function clearSession(): void {
  clearAuthToken();
  saveActiveWorkspaceId(null);
}
