// Paste into the console of your signed-in https://chatgpt.com tab.
// Downloads raw responses, never cookies or authorization headers.
// Set window.AI_LOG_MONTH = 'YYYY-MM' first to skip the prompt (Claude in Chrome
// does: a prompt blocks it). window.AI_LOG_STATUS is 'running', then 'downloaded'.
(async () => {
  if (location.origin !== 'https://chatgpt.com') throw new Error('Run on https://chatgpt.com');
  const month = window.AI_LOG_MONTH || prompt('Month to collect (YYYY-MM):');
  if (month === null) return;
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) throw new Error('Expected YYYY-MM');
  window.AI_LOG_STATUS = 'running';
  // Local calendar boundaries, matching the browser timezone.
  const [year, mon] = month.split('-').map(Number);
  const start = new Date(year, mon - 1, 1).getTime() / 1000;
  // Conservative pacing; background tabs may stretch these waits further.
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const pause = () => sleep(10000);
  const stamp = value => typeof value === 'number' ? value : Date.parse(value) / 1000;
  let token;
  let requestCount = 0;
  console.info('[ai-log] Starting. Requests run one at a time, at least 10 seconds apart.');
  async function get(path) {
    const label = path.split('?')[0];
    const number = ++requestCount;
    console.info(`[ai-log] Request ${number}: waiting 10 seconds before ${label}`);
    await pause();
    let r;
    for (let attempt = 0; attempt < 4; attempt++) {
      console.info(`[ai-log] Request ${number}: fetching (attempt ${attempt + 1})`);
      r = await fetch(path, {
        signal: AbortSignal.timeout(90000),
        credentials: 'same-origin',
        headers: token ? {Authorization: `Bearer ${token}`} : {},
      });
      if (r.status !== 429 || attempt === 3) break;
      const retryAfter = r.headers.get('retry-after');
      const seconds = retryAfter === null ? NaN : Number(retryAfter);
      const requested = Number.isFinite(seconds) ? seconds * 1000
        : Date.parse(retryAfter || '') - Date.now();
      const wait = Math.max(60000 * (2 ** attempt), Number.isFinite(requested) ? requested : 0);
      console.info(`Rate limited; waiting at least ${Math.ceil(wait / 60000)} minutes.`);
      await sleep(wait);
    }
    console.info(`[ai-log] Request ${number}: HTTP ${r.status}`);
    if (!r.ok) throw new Error(`Request stopped: HTTP ${r.status}`);
    if (!(r.headers.get('content-type') || '').includes('application/json')) {
      throw new Error('Expected JSON; the browser may be showing a challenge');
    }
    return r.json();
  }
  const bundle = {
    format: 'ai-log-chatgpt-browser-v1', month,
    timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    collected_at: new Date().toISOString(), listings: [], conversations: [],
    warnings: [], complete: false,
  };
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(bundle)], {type: 'application/json'}));
    const a = document.createElement('a');
    a.href = url; a.download = `chatgpt-browser-${month}.json`; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }
  try {
    // Session token stays in this closure and is never included in the download.
    const session = await get('/api/auth/session');
    token = session.accessToken;
    const chats = new Map();
    for (const archived of [false, true]) {
      for (const origin of ['exclude_conversation_origin', 'conversation_origin']) {
        const seen = new Set();
        let stopped = false;
        for (let offset = 0; offset < 10000; offset += 20) {
          const q = new URLSearchParams({[origin]: 'tpp', expand: 'false', hide_snorlax: 'false',
            is_archived: String(archived), is_starred: 'false', limit: '20', order: 'updated', offset: String(offset)});
          const data = await get(`/backend-api/conversations?${q}`);
          if (!Array.isArray(data.items)) throw new Error('Unexpected chat-list format');
          bundle.listings.push({archived, origin, offset, data});
          console.info(`[ai-log] Listed ${data.items.length} chats at offset ${offset} (archived=${archived}, origin=${origin}).`);
          if (!data.items.length) { stopped = true; break; }
          let fresh = 0;
          for (const c of data.items) {
            if (!c.id || seen.has(c.id)) continue;
            seen.add(c.id); fresh++;
            const updated = stamp(c.update_time);
            if (!Number.isFinite(updated) || updated >= start) chats.set(c.id, c);
          }
          if (!fresh) throw new Error('Pagination repeated a page; refusing to loop');
          if (data.items.every(c => Number.isFinite(stamp(c.update_time)) && stamp(c.update_time) < start)) {
            stopped = true; break;
          }
          // Do not trust `total`: observed lists reported 21 for a 20-item page.
        }
        if (!stopped) throw new Error('Listing safety limit reached');
      }
    }
    console.info(`Found ${chats.size} chats updated since ${month}; collecting details slowly.`);
    for (const [id] of chats) {
      if (!/^[a-f0-9-]{36}$/i.test(id)) throw new Error('Unexpected conversation ID');
      const data = await get(`/backend-api/conversations/${id}?num_turns=10&include_has_versions=true`);
      if (!Array.isArray(data.messages) || !data.page_info) throw new Error('Unexpected conversation format');
      const record = {id, data, pages: [], history_complete: false};
      bundle.conversations.push(record);
      const messages = new Map(data.messages.map(m => [m.id, m]));
      const seenCursors = new Set();
      let info = data.page_info;
      while (info.has_previous_page) {
        const cursor = info.start_cursor;
        if (!cursor || seenCursors.has(cursor)) throw new Error('Message pagination cursor did not advance');
        seenCursors.add(cursor);
        if (seenCursors.size > 10000) throw new Error('Message-page safety limit reached');
        const q = new URLSearchParams({before: cursor, num_turns: '10', include_has_versions: 'true'});
        const older = await get(`/backend-api/conversations/${id}/messages?${q}`);
        if (!Array.isArray(older.messages) || !older.page_info) throw new Error('Unexpected message-page format');
        record.pages.push(older);
        for (const message of older.messages) {
          if (!messages.has(message.id)) messages.set(message.id, message);
        }
        data.messages = [...messages.values()];
        info = older.page_info;
        console.info(`[ai-log] Collected ${record.pages.length + 1} pages for this chat (${messages.size} messages).`);
      }
      // Keep original page_info and raw pages; don't claim versions/branches are complete.
      record.history_complete = !data.page_info.has_next_page;
      if (!record.history_complete) bundle.warnings.push(`Conversation ${id} reports newer pages; capture is partial.`);
      // ChatGPT's captured frontend uses this endpoint for full-tree history.
      // Keep it alongside paginated records: each source can contain extra messages.
      const tree = await get(`/backend-api/conversation/${id}`);
      if (!tree.mapping || typeof tree.mapping !== 'object' || Array.isArray(tree.mapping)) {
        throw new Error('Full-tree endpoint returned no mapping; branch coverage is unverified');
      }
      if ((tree.conversation_id || tree.id) !== id) throw new Error('Full-tree conversation ID mismatch');
      record.full_tree = tree;
      record.branch_tree_received = true;
      let added = 0;
      for (const node of Object.values(tree.mapping)) {
        const message = node?.message;
        if (message?.id && !messages.has(message.id)) {
          messages.set(message.id, message); added++;
        }
      }
      data.messages = [...messages.values()];
      console.info(`[ai-log] Full tree added ${added} messages, including alternate versions where available.`);
      console.info(`Collected ${bundle.conversations.length}/${chats.size}`);
    }
    bundle.collection_finished = true;
    // Remain explicitly incomplete until all coverage checks are implemented.
    bundle.warnings.push('Full trees requested; coverage against the official export, project-only chats, and attachments still require verification.');
  } catch (error) {
    bundle.warnings.push(String(error.message || error));
    console.warn('Collection stopped. Downloading the partial capture; do not treat it as a complete export.');
  } finally {
    token = undefined;
    download();
    window.AI_LOG_STATUS = 'downloaded';
    console.info('Capture downloaded. Keep it private; it contains conversation content.');
  }
})();
