// Click a screenshot to view it full size; swipe, drag or use ← → to move between them.
(function () {
  var imgs = Array.prototype.slice.call(document.querySelectorAll('.shots img'));
  if (!imgs.length || !window.HTMLDialogElement) return;
  var lang = document.documentElement.lang.indexOf('zh') === 0;
  var dlg = document.createElement('dialog');
  dlg.className = 'viewer';
  dlg.setAttribute('aria-label', lang ? '截图预览' : 'Screenshot viewer');
  var slides = imgs.map(function (img) {
    var cap = img.closest('figure').querySelector('figcaption');
    return '<div class="slide"><img src="' + img.getAttribute('src') + '" alt="' + img.alt.replace(/"/g, '&quot;') + '">' +
      (cap ? '<div class="cap"><b>' + cap.querySelector('b').textContent + '</b>' + cap.querySelector('span').textContent + '</div>' : '') + '</div>';
  }).join('');
  dlg.innerHTML = '<div class="track">' + slides + '</div><span class="count"></span>' +
    '<button class="prev" aria-label="' + (lang ? '上一张' : 'Previous') + '">‹</button>' +
    '<button class="next" aria-label="' + (lang ? '下一张' : 'Next') + '">›</button>' +
    '<button class="close" autofocus aria-label="' + (lang ? '关闭' : 'Close') + '">×</button>';
  document.body.appendChild(dlg);
  var track = dlg.querySelector('.track'), count = dlg.querySelector('.count'), at = 0;
  function show(i) {
    at = (i + imgs.length) % imgs.length;
    track.style.transform = 'translateX(' + (-100 * at) + '%)';
    count.textContent = (at + 1) + ' / ' + imgs.length;
  }
  imgs.forEach(function (img, i) {
    img.tabIndex = 0;
    img.setAttribute('role', 'button');
    function open() { show(i); dlg.showModal(); }
    img.addEventListener('click', open);
    img.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
  });
  dlg.querySelector('.prev').addEventListener('click', function () { show(at - 1); });
  dlg.querySelector('.next').addEventListener('click', function () { show(at + 1); });
  dlg.querySelector('.close').addEventListener('click', function () { dlg.close(); });
  dlg.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowLeft') show(at - 1);
    if (e.key === 'ArrowRight') show(at + 1);
  });
  // Drag or swipe; a tap on the dark area closes.
  var x0 = null, dx = 0, moved = false;
  track.addEventListener('pointerdown', function (e) { x0 = e.clientX; dx = 0; moved = false; track.classList.add('dragging'); track.setPointerCapture(e.pointerId); });
  track.addEventListener('pointermove', function (e) {
    if (x0 === null) return;
    dx = e.clientX - x0;
    if (Math.abs(dx) > 5) moved = true;
    track.style.transform = 'translateX(calc(' + (-100 * at) + '% + ' + dx + 'px))';
  });
  function end(e) {
    if (x0 === null) return;
    track.classList.remove('dragging');
    var w = track.clientWidth;
    if (moved && Math.abs(dx) > w * 0.15) show(at + (dx < 0 ? 1 : -1)); else show(at);
    if (!moved && e.target.tagName !== 'IMG') dlg.close();
    x0 = null;
  }
  track.addEventListener('pointerup', end);
  track.addEventListener('pointercancel', end);
})();
