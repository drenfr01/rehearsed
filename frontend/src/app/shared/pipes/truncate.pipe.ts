import { Pipe, PipeTransform } from '@angular/core';
import { truncateText } from '@core/utils/format.util';

@Pipe({ name: 'truncate' })
export class TruncatePipe implements PipeTransform {
  transform(value: string | null | undefined, maxLength = 100): string {
    return truncateText(value, maxLength);
  }
}
