/* No tracking or storage; explicit language links always win. */
(function () {
  function resolve(preferred) {
    for (var i = 0; i < preferred.length; i++) {
      var p = preferred[i].replace(/_/g, '-').toLowerCase().split('-');
      var code = p[0];
      if (code === 'sr') return p.indexOf('me') >= 0 ? 'cnr' : p.indexOf('latn') >= 0 ? 'sr-Latn' : 'sr-Cyrl';
      if (code === 'sh') return 'sr-Latn';
      if (['hr','bs','cnr','en','ru','es','sl','mk','de'].indexOf(code) >= 0) return code;
    }
    return 'en';
  }
  var body = document.body;
  if (body.hasAttribute('data-detect-language')) {
    var available = (body.getAttribute('data-locales') || 'en').split(' ');
    var locale = resolve(navigator.languages || [navigator.language || 'en']);
    if (available.indexOf(locale) < 0) {
      locale = ['sr-Cyrl','hr','bs','cnr'].indexOf(locale) >= 0 && available.indexOf('sr-Latn') >= 0 ? 'sr-Latn' : 'en';
    }
    if (locale !== 'en') window.location.replace('./' + locale + '/' + window.location.hash);
  }
  document.querySelectorAll('[data-vote-demo]').forEach(function (demo) {
    demo.querySelectorAll('button').forEach(function (button) {
      button.addEventListener('click', function () {
        demo.querySelectorAll('button').forEach(function (other) { other.setAttribute('aria-pressed', String(other === button)); });
        demo.querySelector('.vote-result').textContent = button.getAttribute('data-result');
      });
    });
  });
})();
