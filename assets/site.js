(() => {
  const controls = document.querySelector('[data-catalog-controls]');
  if (controls) {
    const search = controls.querySelector('[data-search]');
    const topic = controls.querySelector('[data-topic]');
    const edition = controls.querySelector('[data-edition]');
    const entries = Array.from(document.querySelector('[data-entries]').children, row => ({
      row,
      text: (row.textContent + ' ' + row.dataset.search).normalize('NFKC').toLowerCase(),
      topic: row.dataset.topic,
      kinds: row.dataset.kinds.split(' ')
    }));
    const count = document.querySelector('[data-results]');
    const empty = document.querySelector('[data-empty]');

    function filter() {
      const words = search.value.normalize('NFKC').toLowerCase().trim().split(/\s+/).filter(Boolean);
      let visible = 0;
      for (const { row, text, topic: key, kinds } of entries) {
        const show = (!topic.value || topic.value === key)
          && (!edition.value || kinds.includes(edition.value))
          && words.every(word => text.includes(word));
        row.hidden = !show;
        if (show) visible += 1;
      }
      count.textContent = `显示 ${visible} / ${entries.length} 篇`;
      empty.hidden = visible !== 0;
    }

    const initialEdition = new URLSearchParams(window.location.search).get('edition');
    if (initialEdition && [...edition.options].some(option => option.value === initialEdition)) {
      edition.value = initialEdition;
    }
    controls.hidden = false;
    count.hidden = false;
    search.addEventListener('input', filter);
    topic.addEventListener('change', filter);
    edition.addEventListener('change', filter);
    document.querySelector('[data-show-papers]')?.addEventListener('click', event => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey) return;
      search.value = '';
      topic.value = '';
      edition.value = 'paper';
      filter();
    });
    window.addEventListener('pageshow', filter);
    filter();
  }

  const meter = document.querySelector('.article-page [data-progress]');
  if (!meter) return;
  const topbar = document.querySelector('.topbar');
  const chapters = Array.from(document.querySelectorAll('.toc a'), link => ({
    link,
    section: document.getElementById(link.hash.slice(1))
  }));
  let scheduled = false;
  let active = null;

  function update() {
    scheduled = false;
    const scroller = document.scrollingElement;
    const range = scroller.scrollHeight - scroller.clientHeight;
    meter.style.transform = `scaleX(${range > 0 ? Math.max(0, Math.min(1, scroller.scrollTop / range)) : 0})`;
    const top = topbar.getBoundingClientRect().bottom + 44;
    let current = null;
    for (const { link, section } of chapters) {
      if (section.getBoundingClientRect().top <= top) current = link;
    }
    if (active === current) return;
    active?.removeAttribute('aria-current');
    current?.setAttribute('aria-current', 'location');
    active = current;
  }

  function scheduleUpdate() {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(update);
  }

  const article = document.querySelector('.reading-layout');
  window.addEventListener('scroll', scheduleUpdate, { passive: true });
  window.addEventListener('resize', scheduleUpdate);
  window.addEventListener('pageshow', scheduleUpdate);
  article.addEventListener('load', scheduleUpdate, true);
  article.addEventListener('toggle', scheduleUpdate, true);
  let expandedForPrint = [];
  window.addEventListener('beforeprint', () => {
    expandedForPrint = Array.from(article.querySelectorAll('details:not([open])'));
    expandedForPrint.forEach(item => { item.open = true; });
  });
  window.addEventListener('afterprint', () => {
    expandedForPrint.forEach(item => { item.open = false; });
    expandedForPrint = [];
    scheduleUpdate();
  });
  scheduleUpdate();
})();
