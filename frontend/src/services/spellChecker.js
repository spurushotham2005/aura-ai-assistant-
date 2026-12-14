/**
 * Local real-time English spelling & common grammar analyzer for AURA composer.
 * Uses Hunspell dictionary (dictionary-en + nspell) loaded lazily once from /assets/dict,
 * with a fast built-in starter lexicon & common typo table so detection works from frame 0.
 */

const TECH_WHITELIST = new Set([
  'aura', 'groq', 'sarvam', 'pollinations', 'jina', 'tavily', 'supabase', 'sqlite',
  'postgres', 'postgresql', 'fastapi', 'uvicorn', 'pydantic', 'vite', 'react', 'jsx',
  'tsx', 'javascript', 'typescript', 'python', 'html', 'css', 'sql', 'json', 'yaml',
  'markdown', 'regex', 'http', 'https', 'localhost', 'oauth', 'csrf', 'jwt', 'sse',
  'api', 'apis', 'ui', 'ux', 'ocr', 'llm', 'llms', 'ai', 'svg', 'png', 'jpg', 'jpeg',
  'webp', 'pdf', 'docx', 'csv', 'txt', 'npm', 'cli', 'sdk', 'rgb', 'async', 'await',
  'backend', 'frontend', 'codebase', 'refactor', 'refactoring', 'debugging', 'chatbot',
  'screenshot', 'screenshots', 'workflow', 'workflows', 'usememo', 'useeffect', 'usestate',
  'ok', 'okay', 'hi', 'hey', 'hello', 'pls', 'plz', 'vs', 'etc', 'eg', 'ie',
]);

// Fast instant fallback typos before async Hunspell dictionary loads (<30ms)
const COMMON_TYPOS = {
  helo: ['hello', 'help', 'hero'],
  helllo: ['hello'],
  hllo: ['hello'],
  wrld: ['world'],
  wrold: ['world'],
  speling: ['spelling', 'selling'],
  spel: ['spell'],
  grammer: ['grammar'],
  gramar: ['grammar'],
  teh: ['the'],
  taht: ['that'],
  waht: ['what'],
  whta: ['what'],
  wich: ['which', 'wish'],
  whihc: ['which'],
  becuase: ['because'],
  beacuse: ['because'],
  becasue: ['because'],
  recieve: ['receive'],
  recieved: ['received'],
  seperate: ['separate'],
  definately: ['definitely'],
  definitly: ['definitely'],
  occured: ['occurred'],
  untill: ['until'],
  langauge: ['language'],
  languge: ['language'],
  mesage: ['message'],
  messge: ['message'],
  pictre: ['picture'],
  picutre: ['picture'],
  iamge: ['image'],
  imgae: ['image'],
  genrate: ['generate'],
  generat: ['generate'],
  genertate: ['generate'],
  creat: ['create'],
  craete: ['create'],
  explian: ['explain'],
  explan: ['explain'],
  explination: ['explanation'],
  progam: ['program'],
  programing: ['programming'],
  javascrip: ['javascript'],
  pyhton: ['python'],
  pythn: ['python'],
  serach: ['search'],
  reserach: ['research'],
  summery: ['summary'],
  sumary: ['summary'],
  thier: ['their'],
  freind: ['friend'],
  beleive: ['believe'],
  acheive: ['achieve'],
  wierd: ['weird'],
  tommorow: ['tomorrow'],
  tomorow: ['tomorrow'],
  accomodate: ['accommodate'],
  occassion: ['occasion'],
  writting: ['writing'],
  runing: ['running'],
  comming: ['coming'],
  begining: ['beginning'],
  neccessary: ['necessary'],
  necesary: ['necessary'],
  sucess: ['success'],
  succesful: ['successful'],
  enviroment: ['environment'],
  goverment: ['government'],
  knowlege: ['knowledge'],
  documnt: ['document'],
  documet: ['document'],
  atatch: ['attach'],
  attatch: ['attach'],
  uplod: ['upload'],
  uploda: ['upload'],
  anaylze: ['analyze'],
  analize: ['analyze'],
  repsonse: ['response'],
  responce: ['response'],
  questoin: ['question'],
  queston: ['question'],
  anwer: ['answer'],
  answr: ['answer'],
  plese: ['please'],
  pleas: ['please'],
  thnak: ['thank'],
  thansk: ['thanks'],
  thnks: ['thanks'],
  wether: ['whether', 'weather'],
  diffrent: ['different'],
  diferent: ['different'],
  availble: ['available'],
  avalable: ['available'],
};

const CONTRACTION_SUGGESTIONS = {
  dont: "don't",
  cant: "can't",
  wont: "won't",
  didnt: "didn't",
  doesnt: "doesn't",
  isnt: "isn't",
  arent: "aren't",
  wasnt: "wasn't",
  werent: "weren't",
  havent: "haven't",
  hasnt: "hasn't",
  hadnt: "hadn't",
  couldnt: "couldn't",
  wouldnt: "wouldn't",
  shouldnt: "shouldn't",
  ive: "I've",
  im: "I'm",
  ill: "I'll",
  id: "I'd",
  thats: "that's",
  whats: "what's",
  heres: "here's",
  theres: "there's",
  youre: "you're",
  theyre: "they're",
};

const STARTER_LEXICON = new Set([
  'the', 'be', 'to', 'of', 'and', 'a', 'in', 'that', 'have', 'i', 'it', 'for', 'not',
  'on', 'with', 'he', 'as', 'you', 'do', 'at', 'this', 'but', 'his', 'by', 'from',
  'they', 'we', 'say', 'her', 'she', 'or', 'an', 'will', 'my', 'one', 'all', 'would',
  'there', 'their', 'what', 'so', 'up', 'out', 'if', 'about', 'who', 'get', 'which',
  'go', 'me', 'when', 'make', 'can', 'like', 'time', 'no', 'just', 'him', 'know',
  'take', 'people', 'into', 'year', 'your', 'good', 'some', 'could', 'them', 'see',
  'other', 'than', 'then', 'now', 'look', 'only', 'come', 'its', 'over', 'think',
  'also', 'back', 'after', 'use', 'two', 'how', 'our', 'work', 'first', 'well',
  'way', 'even', 'new', 'want', 'because', 'any', 'these', 'give', 'day', 'most',
  'us', 'is', 'are', 'was', 'were', 'been', 'being', 'has', 'had', 'did', 'does',
  'please', 'help', 'write', 'explain', 'create', 'generate', 'draw', 'make', 'show',
  'image', 'picture', 'photo', 'code', 'program', 'function', 'java', 'add', 'numbers',
  'sunset', 'futuristic', 'galaxy', 'golden', 'floating', 'mountain', 'cat', 'dog',
  'hello', 'world', 'message', 'text', 'extract', 'screenshot', 'describe', 'analyze',
  'summarize', 'translate', 'fix', 'debug', 'error', 'spelling', 'grammar', 'check',
  'test', 'using', 'multiple', 'block', 'blocks', 'table', 'list', 'file', 'upload',
]);

let nspellInstance = null;
let loadPromise = null;
const readyListeners = new Set();
const spellCache = new Map();

function notifyReady() {
  for (const cb of readyListeners) {
    try {
      cb();
    } catch {
      // ignore callback error
    }
  }
}

export function onSpellCheckerReady(cb) {
  if (typeof cb !== 'function') return () => {};
  readyListeners.add(cb);
  if (nspellInstance) {
    cb();
  }
  return () => readyListeners.delete(cb);
}

export function isFullDictionaryLoaded() {
  return Boolean(nspellInstance);
}

export async function initSpellChecker() {
  if (nspellInstance) return nspellInstance;
  if (loadPromise) return loadPromise;

  loadPromise = (async () => {
    try {
      const [{ default: NSpell }, affResp, dicResp] = await Promise.all([
        import('nspell'),
        fetch('/assets/dict/en.aff'),
        fetch('/assets/dict/en.dic'),
      ]);
      if (!affResp.ok || !dicResp.ok) {
        throw new Error('Failed to load English dictionary assets.');
      }
      const [affText, dicText] = await Promise.all([affResp.text(), dicResp.text()]);
      const checker = new NSpell(affText, dicText);
      for (const word of TECH_WHITELIST) {
        checker.add(word);
        checker.add(word.toUpperCase());
      }
      nspellInstance = checker;
      spellCache.clear();
      notifyReady();
      return checker;
    } catch {
      return null;
    }
  })();

  return loadPromise;
}

function shouldSkipToken(text, start, end, token) {
  if (token.length < 2) return true;
  if (/^\d+$/.test(token)) return true;
  if (/^[A-Z0-9]{2,}$/.test(token)) return true; // acronyms like API, JSON, SQL
  if (/[A-Z]/.test(token.slice(1)) && /[a-z]/.test(token)) return true; // camelCase / PascalCase

  // Skip inside URLs, emails, @mentions, or paths/extensions
  const before = start > 0 ? text[start - 1] : ' ';
  const after = end < text.length ? text[end] : ' ';
  if (before === '@' || before === '/' || before === '\\' || before === '_' || before === '#') {
    return true;
  }
  if (after === '_' || after === '(' || after === '/' || after === '@') {
    return true;
  }
  if (before === '.' || (after === '.' && end + 1 < text.length && /[a-zA-Z]/.test(text[end + 1]))) {
    return true; // filename.ext or domain.com
  }

  const lineStart = text.lastIndexOf('\n', start - 1) + 1;
  const linePrefix = text.slice(lineStart, start);
  if (/https?:\/\/\S*$/.test(linePrefix)) return true;

  return false;
}

function checkWordSpelling(token) {
  const lower = token.toLowerCase();
  if (TECH_WHITELIST.has(lower)) {
    return { valid: true, suggestions: [] };
  }
  if (Object.prototype.hasOwnProperty.call(CONTRACTION_SUGGESTIONS, lower)) {
    return {
      valid: false,
      kind: 'grammar',
      reason: 'Missing apostrophe',
      suggestions: [CONTRACTION_SUGGESTIONS[lower]],
    };
  }
  if (Object.prototype.hasOwnProperty.call(COMMON_TYPOS, lower)) {
    return {
      valid: false,
      kind: 'spelling',
      reason: 'Possible spelling mistake',
      suggestions: COMMON_TYPOS[lower],
    };
  }

  const cacheKey = `${nspellInstance ? 'full' : 'lite'}:${token}`;
  if (spellCache.has(cacheKey)) {
    return spellCache.get(cacheKey);
  }

  let result;
  if (nspellInstance) {
    const cleanStem = token.endsWith("'s") || token.endsWith("'S") ? token.slice(0, -2) : token;
    const isOk =
      nspellInstance.correct(token) ||
      nspellInstance.correct(lower) ||
      (cleanStem !== token && (nspellInstance.correct(cleanStem) || nspellInstance.correct(cleanStem.toLowerCase())));
    if (isOk) {
      result = { valid: true, suggestions: [] };
    } else {
      const rawSug = nspellInstance.suggest(token) || [];
      const unique = Array.from(new Set(rawSug.filter(Boolean))).slice(0, 5);
      result = {
        valid: false,
        kind: 'spelling',
        reason: 'Possible spelling mistake',
        suggestions: unique,
      };
    }
  } else {
    // Starter offline mode while full Hunspell dictionary finishes streaming in
    const cleanStem = lower.endsWith("'s") ? lower.slice(0, -2) : lower;
    if (STARTER_LEXICON.has(lower) || STARTER_LEXICON.has(cleanStem)) {
      result = { valid: true, suggestions: [] };
    } else {
      result = { valid: true, suggestions: [] };
    }
  }

  if (spellCache.size > 2000) {
    spellCache.clear();
  }
  spellCache.set(cacheKey, result);
  return result;
}

const GRAMMAR_PATTERNS = [
  {
    re: /\b([A-Za-z]{2,})\s+\1\b/gi,
    reason: 'Repeated word',
    suggest: (m) => [m[1]],
  },
  {
    re: /\bi\b/g,
    reason: 'Capitalize pronoun "I"',
    suggest: () => ['I'],
    guard: (text, start) => {
      const before = start > 0 ? text[start - 1] : ' ';
      const after = start + 1 < text.length ? text[start + 1] : ' ';
      return !/['.\-_/@]/.test(before) && !/['.\-_/@]/.test(after);
    },
  },
  {
    re: /\b(should|could|would)\s+of\b/gi,
    reason: 'Use "have" instead of "of"',
    suggest: (m) => [`${m[1]} have`],
  },
  {
    re: /\balot\b/gi,
    reason: 'Write as two words',
    suggest: () => ['a lot'],
  },
  {
    re: /\byour\s+welcome\b/gi,
    reason: 'Did you mean "you\'re welcome"?',
    suggest: () => ["you're welcome"],
  },
  {
    re: /\btheir\s+(is|are|was|were)\b/gi,
    reason: 'Use "there" instead of "their"',
    suggest: (m) => [`there ${m[1].toLowerCase()}`],
  },
  {
    re: /\ba\s+([aeiou][a-z]{2,})\b/gi,
    reason: 'Use "an" before a vowel sound',
    suggest: (m) => {
      const next = m[1].toLowerCase();
      if (/^(user|use|uni|eu|one|once)/.test(next)) return [];
      return [`an ${m[1]}`];
    },
  },
];

/**
 * Analyze chat input text for spelling and common English grammar issues.
 * Returns non-overlapping sorted ranges: [{ start, end, word, kind, reason, suggestions }]
 */
export function analyzeSpellingAndGrammar(text, ignoredWords = new Set()) {
  if (!text || typeof text !== 'string' || text.length > 4000) {
    return [];
  }

  const candidates = [];

  // 1. Common English grammar patterns
  for (const rule of GRAMMAR_PATTERNS) {
    rule.re.lastIndex = 0;
    let m;
    while ((m = rule.re.exec(text)) !== null) {
      const matched = m[0];
      const start = m.index;
      const end = start + matched.length;
      if (rule.guard && !rule.guard(text, start, end)) continue;
      if (ignoredWords.has(matched.toLowerCase())) continue;
      const suggestions = rule.suggest(m);
      if (!suggestions.length) continue;
      candidates.push({
        start,
        end,
        word: matched,
        kind: 'grammar',
        reason: rule.reason,
        suggestions,
      });
    }
  }

  // 2. Real-time word-level spellcheck
  const wordRe = /\b[A-Za-z][A-Za-z']*\b/g;
  let wm;
  while ((wm = wordRe.exec(text)) !== null) {
    const token = wm[0];
    const start = wm.index;
    const end = start + token.length;
    if (shouldSkipToken(text, start, end, token)) continue;
    if (ignoredWords.has(token.toLowerCase())) continue;

    // Preserve explicit contraction capitalization if handled by grammar rules
    const check = checkWordSpelling(token);
    if (!check.valid) {
      candidates.push({
        start,
        end,
        word: token,
        kind: check.kind || 'spelling',
        reason: check.reason || 'Possible spelling mistake',
        suggestions: check.suggestions || [],
      });
    }
  }

  // Deduplicate & keep non-overlapping ranges (grammar priority over word spellcheck on exact same span)
  candidates.sort((a, b) => a.start - b.start || (a.kind === 'grammar' ? -1 : 1));
  const merged = [];
  let lastEnd = -1;
  for (const item of candidates) {
    if (item.start >= lastEnd) {
      merged.push(item);
      lastEnd = item.end;
    }
  }
  return merged;
}
