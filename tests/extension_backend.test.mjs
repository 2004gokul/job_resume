import {test} from 'node:test';
import assert from 'node:assert/strict';
import {backendAddress} from '../extension/local-api.mjs';
import {publicJobUrl,verifyResume} from '../extension/handoff-api.mjs';

test('connection can use either local backend port and restores a canonical API base', () => {
  assert.equal(backendAddress('http://127.0.0.1:8001/legacy/'), 'http://127.0.0.1:8001/legacy');
  assert.equal(backendAddress('http://127.0.0.1:8000/'), 'http://127.0.0.1:8000/legacy');
});

test('handoff links only open public HTTPS job pages', () => {
  assert.equal(publicJobUrl('https://www.linkedin.com/jobs/view/123/'),'https://www.linkedin.com/jobs/view/123/');
  for(const value of ['javascript:alert(1)','http://example.com/job','https://user:secret@example.com/job','https://127.0.0.1/job','https://10.1.2.3/job','https://example.com:8443/job','https://jobs.local/job'])assert.throws(()=>publicJobUrl(value));
});

test('approved download requires a real PDF and its exact fingerprint', async () => {
  const bytes=new TextEncoder().encode('%PDF-test-approved-resume').buffer;
  const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');
  assert.equal(await verifyResume(bytes,hash),true);
  await assert.rejects(()=>verifyResume(bytes,'0'.repeat(64)));
  await assert.rejects(()=>verifyResume(new TextEncoder().encode('not a PDF').buffer,hash));
});

test('pairing key cannot be directed to external origins or other local apps', () => {
  for (const address of [
    'https://example.com/legacy', 'http://127.0.0.1:3001/legacy',
    'http://127.0.0.1.example.com:8001/legacy', 'http://127.0.0.1:8001/other',
    'http://user:secret@127.0.0.1:8001/legacy', 'http://127.0.0.1:8001/legacy?forward=elsewhere',
    'http://127.0.0.1:8001/legacy#secret', 'javascript:alert(1)', 'not a URL',
  ]) assert.throws(() => backendAddress(address));
});
