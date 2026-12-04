// The screen the console is on. A small one (a phone) has room for one thing at a time, so what sits beside a page
// on a desk is drawn over it there, and starts closed. This is the one place that says how narrow small is: the
// stylesheets name the same width.
const SMALL = "(max-width: 760px)";

/** Whether the screen is a small one now. */
export const small = () => matchMedia(SMALL).matches;
