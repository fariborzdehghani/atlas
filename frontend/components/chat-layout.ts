export function observeChatInsets(
  page: HTMLElement,
  scroll: HTMLElement,
  composer: HTMLElement,
  onResize?: () => void,
) {
  const update = () => {
    page.style.setProperty("--chat-scrollbar-width", scroll.offsetWidth - scroll.clientWidth + "px");
    page.style.setProperty("--chat-composer-height", composer.offsetHeight + "px");
    onResize?.();
  };
  update();
  const observer = new ResizeObserver(update);
  observer.observe(scroll);
  observer.observe(composer);
  return () => observer.disconnect();
}
