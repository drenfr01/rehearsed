import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  computed,
  input,
  model,
  output,
  signal,
  viewChild,
} from '@angular/core';
import { disabled as formDisabled, form, FormField, max, min } from '@angular/forms/signals';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatTooltipModule } from '@angular/material/tooltip';
import { WhiteboardCommand, WhiteboardTool } from '@core/models/whiteboard.model';

export interface PenColorSwatch {
  readonly hex: string;
  readonly label: string;
}

export const PEN_COLORS: readonly PenColorSwatch[] = [
  { hex: '#1e293b', label: 'Slate' },
  { hex: '#0d9488', label: 'Teal' },
  { hex: '#e11d48', label: 'Coral' },
];

interface StampDraftModel {
  label: string;
  groupCount: number;
  slope: number;
  intercept: number;
}

@Component({
  selector: 'app-whiteboard-toolbar',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormField, MatButtonModule, MatIconModule, MatTooltipModule],
  templateUrl: './whiteboard-toolbar.component.html',
  styleUrl: './whiteboard-toolbar.component.css',
})
export class WhiteboardToolbarComponent {
  private readonly labelInputRef = viewChild<ElementRef<HTMLInputElement>>('labelInput');

  readonly activeTool = model<WhiteboardTool>('pen');
  readonly activePenColor = model<string>(PEN_COLORS[0].hex);
  readonly boardVersion = input<number>(0);
  readonly canUndo = input<boolean>(false);
  readonly canRedo = input<boolean>(false);
  readonly disabled = input<boolean>(false);

  readonly action = output<WhiteboardCommand>();

  protected readonly penColors = PEN_COLORS;

  private readonly stampDraft = signal<StampDraftModel>({
    label: '',
    groupCount: 3,
    slope: 1,
    intercept: 0,
  });

  protected readonly stampForm = form(this.stampDraft, (schema) => {
    formDisabled(schema, () => this.disabled());
    min(schema.groupCount, 1);
    max(schema.groupCount, 50);
  });

  readonly labelText = computed(() => this.stampDraft().label.trim());

  focusLabelInput(): void {
    this.labelInputRef()?.nativeElement.focus();
  }

  protected selectTool(tool: WhiteboardTool): void {
    this.activeTool.set(tool);
  }

  protected selectPenColor(color: string): void {
    this.activePenColor.set(color);
    this.activeTool.set('pen');
  }

  protected onStampGroup(): void {
    const draft = this.stampDraft();
    const rawCount = Number(draft.groupCount);
    const itemCount = Number.isFinite(rawCount)
      ? Math.max(1, Math.min(50, Math.round(rawCount)))
      : 3;
    this.action.emit({
      type: 'stampGroup',
      itemCount,
      label: draft.label.trim(),
    });
  }

  protected onStampLine(): void {
    const draft = this.stampDraft();
    const rawSlope = Number(draft.slope);
    const rawIntercept = Number(draft.intercept);
    this.action.emit({
      type: 'stampLine',
      slope: Number.isFinite(rawSlope) ? rawSlope : 0,
      yIntercept: Number.isFinite(rawIntercept) ? rawIntercept : 0,
      label: draft.label.trim(),
    });
  }

  protected onUndo(): void {
    this.action.emit({ type: 'undo' });
  }

  protected onRedo(): void {
    this.action.emit({ type: 'redo' });
  }

  protected onClear(): void {
    this.action.emit({ type: 'clearBoard' });
  }
}
