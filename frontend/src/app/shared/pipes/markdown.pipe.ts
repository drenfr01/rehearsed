import { inject, Pipe, PipeTransform, SecurityContext } from '@angular/core';
import { DomSanitizer } from '@angular/platform-browser';
import { marked } from 'marked';

/**
 * Pure pipe that converts Markdown strings into sanitized HTML for `[innerHTML]` bindings.
 */
@Pipe({ name: 'markdown' })
export class MarkdownPipe implements PipeTransform {
  private readonly sanitizer = inject(DomSanitizer);

  transform(value: string | null | undefined): string {
    if (!value) return '';
    const html = marked.parse(value, { async: false, breaks: true });
    return this.sanitizer.sanitize(SecurityContext.HTML, html) ?? '';
  }
}
