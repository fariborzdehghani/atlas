"""Size source-figure HTML inside Open WebUI's opaque-origin iframe sandbox."""
import re


FIGURE_RESIZE_BRIDGE = '''<style id="technical-figure-style">
html{height:auto;min-height:0;scrollbar-width:none!important}
body{margin:0;padding:12px;box-sizing:border-box;scrollbar-width:none!important}
figure{margin:0}
img{display:block;max-width:100%;height:auto}
html::-webkit-scrollbar,body::-webkit-scrollbar{display:none!important;width:0!important;height:0!important}
</style>
<script id="technical-figure-resize">
(() => {
  if (window.parent === window) return;
  let pending = false;
  let previous = 0;
  const report = () => {
    pending = false;
    const body = document.body;
    if (!body) return;
    const style = getComputedStyle(body);
    const height = Math.ceil(body.getBoundingClientRect().height +
      (parseFloat(style.marginTop) || 0) + (parseFloat(style.marginBottom) || 0)) + 2;
    if (height > 0 && height !== previous) {
      previous = height;
      window.parent.postMessage({type: 'iframe:height', height}, '*');
    }
  };
  const schedule = () => {
    if (!pending) {
      pending = true;
      requestAnimationFrame(report);
    }
  };
  const start = () => {
    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(schedule).observe(document.body);
    document.querySelectorAll('img').forEach(image => {
      image.addEventListener('load', schedule);
      image.addEventListener('error', schedule);
    });
    if (document.fonts) document.fonts.ready.then(schedule);
    schedule();
  };
  window.addEventListener('load', schedule);
  window.addEventListener('resize', schedule);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start, {once: true});
  else start();
})();
</script>'''


def resize_figure_embed(content):
    """Remove legacy wrapper prose, keep source bytes, and size the iframe."""
    # These are the known caption/footer elements emitted by the asset gateway.
    # Clean before checking the bridge: older saved gateway responses may already
    # contain the resize script alongside their redundant visible footer.
    for tag in ('figcaption', 'p'):
        content = re.sub(r'<'+tag+r'\b[^>]*>.*?</'+tag+r'\s*>', '', content, flags=re.I | re.S)
    if FIGURE_RESIZE_BRIDGE in content:
        return content
    # Upgrade older gateway bridges too, rather than retaining their previous
    # scrollbar behavior. Unmarked legacy styles are harmless; the current
    # marked style and resize script must each be installed only once.
    for tag, identifier in (('script', 'technical-figure-resize'), ('style', 'technical-figure-style')):
        content = re.sub(r'<'+tag+r'\b[^>]*\bid=[\"\']'+identifier+r'[\"\'][^>]*>.*?</'+tag+r'\s*>',
                         '', content, flags=re.I | re.S)
    if re.search(r'</body\s*>', content, flags=re.I):
        return re.sub(r'</body\s*>', lambda _: FIGURE_RESIZE_BRIDGE+'</body>', content, count=1, flags=re.I)
    return content+FIGURE_RESIZE_BRIDGE
