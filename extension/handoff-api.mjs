// These helpers never send pairing keys to job portals.
export function publicJobUrl(value) {
  let url;
  try {url=new URL(value);} catch {throw new Error("This job URL is invalid.");}
  const host=url.hostname.toLowerCase();
  if(url.protocol!=="https:"||url.username||url.password||url.port||!host.includes(".")||host==="localhost"||host.endsWith(".local")||host.endsWith(".internal")||host.endsWith(".localhost")||/^(127\.|10\.|192\.168\.|169\.254\.|0\.|172\.(1[6-9]|2\d|3[01])\.)/.test(host))throw new Error("Use a public HTTPS job posting.");
  return url.href;
}
export async function verifyResume(bytes, expectedHash) {
  if(bytes.byteLength>12*1024*1024||new TextDecoder().decode(bytes.slice(0,5))!=="%PDF-")throw new Error("The approved file is not a supported PDF.");
  const hash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes)),x=>x.toString(16).padStart(2,"0")).join("");
  if(hash!==expectedHash)throw new Error("Downloaded resume does not match the approved fingerprint.");
  return true;
}
