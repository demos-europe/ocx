#!/usr/bin/env node
// SPDX-FileCopyrightText: 2026 DEMOS plan GmbH
// SPDX-License-Identifier: Apache-2.0
// Checks OCX deliveries on disk: schema validity plus the cross-document rules of spec/ocx.md.
// Usage: node tools/check-delivery.mjs [<delivery-dir> ...]   (default: every folder below examples/)
// A delivery dir holds manifest.json, entries-<n>.json, optionally delivery-*.json and attachments/<id>/<file>.

import Ajv2020 from 'ajv/dist/2020.js';
import addFormats from 'ajv-formats';
import { createHash } from 'node:crypto';
import { readdirSync, readFileSync, statSync, existsSync } from 'node:fs';
import { join, dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const version = '0.1';
const schemaDir = join(root, 'schemas', version);

const ajv = new Ajv2020({ allErrors: true, strict: true, discriminator: true });
addFormats(ajv);
for (const file of ['common', 'manifest', 'entries', 'delivery', 'problem', 'capabilities', 'modules/tags']) {
  ajv.addSchema(JSON.parse(readFileSync(join(schemaDir, `${file}.schema.json`), 'utf8')));
}
const id = (name) => `https://demos-europe.github.io/ocx/schemas/${version}/${name}.schema.json`;
const validators = {
  manifest: ajv.getSchema(id('manifest')),
  entries: ajv.getSchema(id('entries')),
  delivery: ajv.getSchema(id('delivery')),
};

const readJson = (p) => JSON.parse(readFileSync(p, 'utf8'));

// RFC 6901 JSON Pointer; undefined if it does not resolve.
function resolvePointer(doc, pointer) {
  if (doc === undefined) return undefined;
  if (pointer === '') return doc;
  return pointer.split('/').slice(1).map((t) => t.replace(/~1/g, '/').replace(/~0/g, '~'))
    .reduce((node, token) => (node !== null && typeof node === 'object' && token in node ? node[token] : undefined), doc);
}

function checkDelivery(dir) {
  const errors = [];
  const fail = (msg) => errors.push(msg);
  const validate = (kind, data, file) => {
    if (!validators[kind](data)) {
      for (const e of validators[kind].errors) fail(`${file}${e.instancePath}: ${e.message}`);
    }
  };

  const manifest = readJson(join(dir, 'manifest.json'));
  validate('manifest', manifest, 'manifest.json');

  const partFiles = readdirSync(dir).filter((f) => /^entries-\d+\.json$/.test(f)).sort();
  const entries = [];
  const seenParts = new Set();
  for (const file of partFiles) {
    const doc = readJson(join(dir, file));
    validate('entries', doc, file);
    if (doc.part?.total !== manifest.counts?.parts) fail(`${file}: part.total ${doc.part?.total} != manifest counts.parts ${manifest.counts?.parts}`);
    if (seenParts.has(doc.part?.index)) fail(`${file}: duplicate part index ${doc.part?.index}`);
    seenParts.add(doc.part?.index);
    entries.push(...(doc.entries ?? []));
  }
  for (let i = 1; i <= (manifest.counts?.parts ?? 0); i++) {
    if (!seenParts.has(i)) fail(`missing part ${i}`);
  }
  if (entries.length !== manifest.counts?.entries) fail(`entries: ${entries.length} != manifest counts.entries ${manifest.counts?.entries}`);

  // Attachments: announced = uploaded, digests and sizes match.
  const announced = new Map((manifest.attachments ?? []).map((a) => [a.id, a]));
  if (announced.size !== manifest.counts?.attachments) fail(`attachments: ${announced.size} announced != counts.attachments ${manifest.counts?.attachments}`);
  const attDir = join(dir, 'attachments');
  for (const [attId, meta] of announced) {
    const p = join(attDir, attId, meta.filename);
    if (!existsSync(p)) { fail(`attachment ${attId}: file ${meta.filename} missing`); continue; }
    const content = readFileSync(p);
    if (content.length !== meta.size) fail(`attachment ${attId}: size ${content.length} != ${meta.size}`);
    const digest = createHash('sha256').update(content).digest('hex');
    if (digest !== meta.sha256) fail(`attachment ${attId}: sha256 mismatch`);
  }

  // Entry rules.
  const modules = new Set((manifest.modules ?? []).map((m) => m.id));
  const senderIds = new Set();
  const referenced = new Set();
  for (const [i, entry] of entries.entries()) {
    const at = `entry ${i + 1} (${entry.senderId})`;
    if (senderIds.has(entry.senderId)) fail(`${at}: senderId used twice in the delivery`);
    senderIds.add(entry.senderId);
    if (entry.kind !== 'statement') continue;

    const originals = entry.attachments.filter((a) => a.role === 'original').length;
    if (originals > 1) fail(`${at}: more than one 'original' attachment`);
    for (const ref of entry.attachments) {
      if (!announced.has(ref.id)) fail(`${at}: attachment ${ref.id} not announced in the manifest`);
      referenced.add(ref.id);
    }
    const orders = entry.sections.map((s) => s.order);
    if (new Set(orders).size !== orders.length) fail(`${at}: section order values not unique`);
    if (!modules.has('tags')) {
      if (entry.tags.length > 0 || entry.sections.some((s) => s.tags.length > 0)) fail(`${at}: tags used but module 'tags' not declared`);
    }
  }
  for (const attId of announced.keys()) {
    if (!referenced.has(attId)) fail(`attachment ${attId}: announced but not referenced by any statement`);
  }

  // Delivery status documents, if present.
  for (const file of readdirSync(dir).filter((f) => /^delivery-.*\.json$/.test(f))) {
    const status = readJson(join(dir, file));
    validate('delivery', status, file);
    if (status.status !== 'done') continue;
    const counts = { created: 0, updated: 0, skipped: 0, failed: 0 };
    const bySender = new Map(entries.map((e) => [e.senderId, e]));
    for (const r of status.results) {
      counts[r.outcome]++;
      for (const w of r.warnings ?? []) {
        if (w.pointer !== null && resolvePointer(bySender.get(r.senderId), w.pointer) === undefined) {
          fail(`${file}: ${r.senderId}: warning pointer ${w.pointer} does not resolve in the entry`);
        }
      }
      if (!senderIds.has(r.senderId)) fail(`${file}: result for unknown senderId ${r.senderId}`);
      if ((r.outcome === 'created' || r.outcome === 'updated') && (r.reason !== null || r.receiverId === null)) {
        fail(`${file}: ${r.senderId}: '${r.outcome}' needs reason null and a receiverId`);
      }
      if ((r.outcome === 'skipped' || r.outcome === 'failed') && r.reason === null) fail(`${file}: ${r.senderId}: '${r.outcome}' needs a reason`);
    }
    for (const k of Object.keys(counts)) {
      if (counts[k] !== status.counts[k]) fail(`${file}: counts.${k} ${status.counts[k]} != ${counts[k]} results`);
    }
    if (status.results.length !== entries.length) fail(`${file}: ${status.results.length} results for ${entries.length} entries`);
    const { progress } = status;
    if (progress === null) {
      fail(`${file}: 'done' needs progress`);
    } else if (progress.totalEntries !== entries.length || progress.processedEntries !== progress.totalEntries) {
      fail(`${file}: progress ${progress.processedEntries}/${progress.totalEntries} != ${entries.length} entries`);
    }
  }

  return errors;
}

let dirs = process.argv.slice(2);
if (dirs.length === 0) {
  const ex = join(root, 'examples', version);
  dirs = readdirSync(ex).map((d) => join(ex, d)).filter((d) => statSync(d).isDirectory());
}
let failed = false;
const capabilitiesExample = join(root, 'examples', version, 'capabilities.json');
if (process.argv.length === 2 && existsSync(capabilitiesExample)) {
  const validateCapabilities = ajv.getSchema(id('capabilities'));
  if (validateCapabilities(readJson(capabilitiesExample))) {
    console.log(`ok    ${capabilitiesExample}`);
  } else {
    failed = true;
    console.log(`FAIL  ${capabilitiesExample}`);
    for (const e of validateCapabilities.errors) console.log(`      ${e.instancePath}: ${e.message}`);
  }
}
for (const dir of dirs) {
  const errors = checkDelivery(dir);
  if (errors.length === 0) {
    console.log(`ok    ${dir}`);
  } else {
    failed = true;
    console.log(`FAIL  ${dir}`);
    for (const e of errors) console.log(`      ${e}`);
  }
}
process.exit(failed ? 1 : 0);
