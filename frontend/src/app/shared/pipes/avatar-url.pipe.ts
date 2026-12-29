import { Pipe, PipeTransform } from '@angular/core';
import { resolveAvatarUrl } from '@core/utils/gcs-uri.util';

@Pipe({ name: 'avatarUrl' })
export class AvatarUrlPipe implements PipeTransform {
  transform(value: string | null | undefined): string {
    return resolveAvatarUrl(value);
  }
}
