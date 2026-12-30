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
import {
  MAX_ARRAY_DIM,
  MAX_GROUP_ITEMS,
  MIN_ARRAY_DIM,
  MIN_GROUP_ITEMS,
  parseMarkedValues,
} from '@core/utils/whiteboard.util';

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
  noteText: string;
  arrayRows: number;
  arrayCols: number;
  lineMin: number;
  lineMax: number;
  lineMarks: string;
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
    noteText: '',
    arrayRows: 3,
    arrayCols: 4,
    lineMin: 0,
    lineMax: 10,
    lineMarks: '',
  });

  protected readonly stampForm = form(this.stampDraft, (schema) => {
    formDisabled(schema, () => this.disabled());
    min(schema.groupCount, MIN_GROUP_ITEMS);
    max(schema.groupCount, MAX_GROUP_ITEMS);
    min(schema.arrayRows, MIN_ARRAY_DIM);
    max(schema.arrayRows, MAX_ARRAY_DIM);
    min(schema.arrayCols, MIN_ARRAY_DIM);
    max(schema.arrayCols, MAX_ARRAY_DIM);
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
      ? Math.max(MIN_GROUP_ITEMS, Math.min(MAX_GROUP_ITEMS, Math.round(rawCount)))
      : 3;
    this.action.emit({
      type: 'stampGroup',
      itemCount,
      label: draft.label.trim(),
    });
  }

  protected onStampBox(): void {
    this.action.emit({ type: 'stampBox', label: this.stampDraft().label.trim() });
  }

  protected onStampNote(): void {
    const draft = this.stampDraft();
    const text = draft.noteText.trim();
    if (!text) return;
    this.action.emit({ type: 'stampNote', text, label: draft.label.trim() });
  }

  protected onStampArray(): void {
    const draft = this.stampDraft();
    const rawRows = Number(draft.arrayRows);
    const rawCols = Number(draft.arrayCols);
    const rows = Number.isFinite(rawRows)
      ? Math.max(MIN_ARRAY_DIM, Math.min(MAX_ARRAY_DIM, Math.round(rawRows)))
      : 1;
    const cols = Number.isFinite(rawCols)
      ? Math.max(MIN_ARRAY_DIM, Math.min(MAX_ARRAY_DIM, Math.round(rawCols)))
      : 1;
    this.action.emit({ type: 'stampArray', rows, cols, label: draft.label.trim() });
  }

  protected onStampNumberLine(): void {
    const draft = this.stampDraft();
    const minValue = Number(draft.lineMin);
    const maxValue = Number(draft.lineMax);
    if (!Number.isFinite(minValue) || !Number.isFinite(maxValue) || minValue >= maxValue) return;
    this.action.emit({
      type: 'stampNumberLine',
      minValue,
      maxValue,
      markedValues: parseMarkedValues(draft.lineMarks),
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
