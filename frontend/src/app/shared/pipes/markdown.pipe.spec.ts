import { TestBed } from '@angular/core/testing';
import { MarkdownPipe } from './markdown.pipe';

describe('MarkdownPipe', () => {
  let pipe: MarkdownPipe;

  beforeEach(() => {
    TestBed.configureTestingModule({});
    pipe = TestBed.runInInjectionContext(() => new MarkdownPipe());
  });

  it('returns empty string for empty or nullish input', () => {
    expect(pipe.transform('')).toBe('');
    expect(pipe.transform(null)).toBe('');
    expect(pipe.transform(undefined)).toBe('');
  });

  it('renders bold text, paragraphs, and bullet lists as HTML', () => {
    const html = pipe.transform("**Baseline**\nHello\n\n- **Do:** First\n- **Don't:** Second");
    expect(html).toContain('<strong>Baseline</strong>');
    expect(html).toContain('<li><strong>Do:</strong> First</li>');
    expect(html).toContain("<li><strong>Don't:</strong> Second</li>");
  });

  it('sanitizes unsafe script tags from markdown input', () => {
    const html = pipe.transform('Safe <script>alert("xss")</script> **text**');
    expect(html).not.toContain('<script>');
    expect(html).toContain('<strong>text</strong>');
  });
});
