const BLOCK_SIZE = 4096;
const URL_SEPARATOR = /[\s<>"'`，。！？；、（）【】《》]/;
const URL_START = /\bhttps?:\/\//i;
const blockLengths = new WeakMap();

function stripTrailingPunctuation(text) {
  const brackets = { ')': '(', ']': '[', '}': '{' };
  const unmatched = new Set();
  const open = { '(': 0, '[': 0, '{': 0 };
  for (let index = 0; index < text.length; index++) {
    const char = text[index];
    if (char in open) open[char]++;
    if (char in brackets) {
      if (open[brackets[char]] > 0) open[brackets[char]]--;
      else unmatched.add(index);
    }
  }
  let end = text.length;
  while (end > 0 && (unmatched.has(end - 1) || '.,;:!?'.includes(text[end - 1]))) end--;
  return text.slice(0, end);
}

function appendPlainText(parent, text) {
  const last = parent.lastChild;
  if (last?.nodeType === Node.TEXT_NODE) last.appendData(text);
  else parent.append(text);
}

function appendLinkified(parent, text) {
  const candidates = /\bhttps?:\/\/[^\s<>"'`，。！？；、（）【】《》]+/gi;
  let start = 0;
  for (const match of text.matchAll(candidates)) {
    const label = stripTrailingPunctuation(match[0]);
    let url;
    try {
      url = new URL(label);
    } catch {
      continue;
    }
    if (!url.hostname || !['http:', 'https:'].includes(url.protocol)) continue;

    const link = document.createElement('a');
    link.className = 'log-link';
    link.href = url.href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.draggable = false;
    link.title = '在浏览器中打开';
    link.textContent = label;
    if (match.index > start) appendPlainText(parent, text.slice(start, match.index));
    parent.append(link);
    start = match.index + label.length;
  }
  if (start < text.length) appendPlainText(parent, text.slice(start));
}

function appendToBlock(block, text) {
  blockLengths.set(block, (blockLengths.get(block) ?? 0) + text.length);

  // 只有最后一个未结束的词可能在下一批输出里变成链接或继续变长。
  const tail = block.lastElementChild;
  if (tail?.classList.contains('log-tail')) {
    const separator = text.search(URL_SEPARATOR);
    const end = separator < 0 ? text.length : separator;
    if (end > 0) {
      const next = text.slice(0, end);
      const combined = tail.textContent + next;
      if (!tail.firstElementChild && !URL_START.test(combined)) {
        tail.firstChild.appendData(next);
      } else {
        tail.replaceChildren();
        appendLinkified(tail, combined);
      }
    }
    if (separator < 0) return;
    tail.classList.remove('log-tail');
    text = text.slice(end);
  }

  let pending = text.length;
  while (pending > 0 && !URL_SEPARATOR.test(text[pending - 1])) pending--;
  appendLinkified(block, text.slice(0, pending));
  if (pending < text.length) {
    const token = document.createElement('span');
    token.className = 'log-tail';
    appendLinkified(token, text.slice(pending));
    block.append(token);
  }
}

function trimPrefix(parent, count) {
  while (count > 0) {
    const node = parent.firstChild;
    const length = node.textContent.length;
    if (count < length) {
      if (node.nodeType === Node.TEXT_NODE) node.deleteData(0, count);
      else if (node.tagName === 'A') node.replaceWith(node.textContent.slice(count));
      else trimPrefix(node, count);
      return;
    }
    count -= length;
    node.remove();
  }
}

export default {
  template: '<div ref="output" tabindex="0" aria-label="日志内容"></div>',

  methods: {
    shouldFollow() {
      const output = this.$refs.output;
      const selection = window.getSelection();
      const selecting = selection && !selection.isCollapsed &&
        (output.contains(selection.anchorNode) || output.contains(selection.focusNode));
      return !selecting && output.scrollHeight - output.scrollTop - output.clientHeight <= 4;
    },

    appendBlocks(text, stopNotice) {
      const output = this.$refs.output;
      const block = output.lastElementChild;
      const length = blockLengths.get(block);
      const endsWithBreak = block?.lastChild?.textContent.endsWith('\n');
      if (block && (!endsWithBreak || length < BLOCK_SIZE)) {
        const limit = Math.max(0, BLOCK_SIZE - length);
        const previousBreak = text.lastIndexOf('\n', limit);
        const nextBreak = endsWithBreak ? -1 : text.indexOf('\n');
        const boundary = previousBreak >= 0 ? previousBreak : nextBreak;
        const end = text.length <= limit || (boundary < 0 && !endsWithBreak)
          ? text.length : boundary + 1;
        if (end > 0) {
          appendToBlock(block, text.slice(0, end));
          text = text.slice(end);
        }
      }

      while (text) {
        // 从换行边界分段，连续输出只重新折行最后一小段。
        let end = text.length;
        if (text.length > BLOCK_SIZE) {
          const previousBreak = text.lastIndexOf('\n', BLOCK_SIZE);
          const nextBreak = previousBreak < 0 ? text.indexOf('\n', BLOCK_SIZE) : previousBreak;
          if (nextBreak >= 0) end = nextBreak + 1;
        }
        const block = document.createElement('div');
        appendToBlock(block, text.slice(0, end));
        output.appendChild(block);
        text = text.slice(end);
      }

      if (stopNotice) {
        const block = document.createElement('div');
        const notice = document.createElement('span');
        notice.className = 'log-stop-notice';
        const sourceEnd = stopNotice.indexOf(' ') + 1;
        const source = document.createElement('span');
        source.className = 'log-stop-source';
        source.textContent = stopNotice.slice(0, sourceEnd);
        notice.append(source, stopNotice.slice(sourceEnd, -1));
        block.append(notice, '\n');
        blockLengths.set(block, stopNotice.length);
        output.appendChild(block);
      }
    },

    trimBlocks(count) {
      const output = this.$refs.output;
      while (count > 0 && output.firstElementChild) {
        const block = output.firstElementChild;
        const length = blockLengths.get(block);
        if (count < length) {
          trimPrefix(block, count);
          blockLengths.set(block, length - count);
          return;
        }
        count -= length;
        block.remove();
      }
    },

    appendText(remove, text, stopNotice) {
      const output = this.$refs.output;
      const follow = this.shouldFollow();
      let anchor;
      let anchorNode;
      let anchorTop;
      if (remove && !follow) {
        const bounds = output.getBoundingClientRect();
        anchor = document.caretRangeFromPoint(bounds.left + 20, bounds.top + 8);
        if (anchor && output.contains(anchor.startContainer)) {
          anchorNode = anchor.startContainer;
          anchorTop = anchor.getBoundingClientRect().top;
        }
      }

      this.trimBlocks(remove);
      this.appendBlocks(text, stopNotice);

      if (follow) {
        output.scrollTop = output.scrollHeight;
      } else if (anchorNode && anchor.startContainer === anchorNode && output.contains(anchorNode)) {
        output.scrollTop += anchor.getBoundingClientRect().top - anchorTop;
      }
    },

    replaceText(text, reset, stopNotice) {
      const output = this.$refs.output;
      const follow = reset || this.shouldFollow();
      const scroll = output.scrollTop;
      output.replaceChildren();
      this.appendBlocks(text, stopNotice);
      output.scrollTop = follow ? output.scrollHeight : scroll;
    },
  },
};
