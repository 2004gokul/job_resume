// Pairing keys may only be sent to the local application's supported ports.
export const DEFAULT_BACKEND = "http://127.0.0.1:8000/legacy";

export function backendAddress(value) {
  let url;
  try { url = new URL(value); } catch { throw new Error("Enter the local backend address shown in Connections."); }
  if (url.protocol !== "http:" || url.hostname !== "127.0.0.1" ||
      !["8000", "8001"].includes(url.port) || url.username || url.password ||
      url.search || url.hash || !["", "/", "/legacy", "/legacy/"].includes(url.pathname)) {
    throw new Error("Use http://127.0.0.1:8000/legacy or http://127.0.0.1:8001/legacy.");
  }
  return `${url.origin}/legacy`;
}
