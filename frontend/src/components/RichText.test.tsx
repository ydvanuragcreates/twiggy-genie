import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { RichText } from "./RichText";

const html = (text: string) => renderToStaticMarkup(<RichText text={text} />);

describe("RichText", () => {
  it("never renders model output as HTML", () => {
    const out = html('<img src=x onerror="alert(1)"> **<script>x</script>**');
    expect(out).not.toContain("<img");
    expect(out).not.toContain("<script>");
    expect(out).toContain("&lt;img");
  });

  it("keeps a numbered list together across blank lines and keeps its numbering", () => {
    const out = html("Options:\n\n1. Dosa\n\n2. Paneer\n\n3. Pav Bhaji\n\nWant one?");
    expect(out.match(/<ol/g)).toHaveLength(1);
    expect(out.match(/<li /g)).toHaveLength(3);
    expect(out).toContain('<ol start="1"');
    expect(out).toMatch(/>1<\/span>.*>2<\/span>.*>3<\/span>/);
    expect(out).toMatch(/<p[^>]*>Want one\?<\/p>/);
  });

  it("renders bullets and bold", () => {
    const out = html("- **Total:** ₹544\n- ETA: 17 min");
    expect(out).toContain("<ul");
    expect(out).toContain('<strong class="font-semibold text-ink">Total:</strong>');
    expect(out).toMatch(/<span class="[^"]*font-semibold[^"]*">₹544<\/span>/);
  });

  it("joins indented continuation lines into the list item", () => {
    const out = html("1. **Dosa** — Sweet Corner\n   ₹272 · spice 4");
    expect(out.match(/<li /g)).toHaveLength(1);
    expect(out).toMatch(/Sweet Corner · <span[^>]*>₹272<\/span> · spice 4/);
  });

  it("highlights prices and makes a closing question stand out", () => {
    const out = html("That's ₹1,250 in total.\n\nShall I place it?");
    expect(out).toMatch(/<span[^>]*>₹1,250<\/span>/);
    expect(out).toMatch(/<p class="font-medium text-ink">Shall I place it\?<\/p>/);
    expect(out).toMatch(/<p>That&#x27;s/);
  });
});
