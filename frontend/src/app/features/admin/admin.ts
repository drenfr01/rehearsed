import { Component, computed, DestroyRef, effect, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterModule } from '@angular/router';
import { FormBuilder, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatTableModule } from '@angular/material/table';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatDialogModule, MatDialog } from '@angular/material/dialog';
import { MatSnackBar, MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { UserCreateWritable, UserResponse } from '@core/api';
import { AdminService } from '@core/services/admin.service';
import { extractHttpErrorMessage } from '@core/utils/http-error.util';
import { safeResourceValue, updateResourceValue } from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';
import {
  EditUserDialog,
  EditUserDialogData,
  EditUserDialogResult,
} from '@shared/dialogs/edit-user-dialog/edit-user-dialog';

@Component({
  selector: 'app-admin',
  imports: [
    RouterModule,
    ReactiveFormsModule,
    MatTableModule,
    MatButtonModule,
    MatIconModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatSlideToggleModule,
    MatDialogModule,
    MatSnackBarModule,
    MatTooltipModule,
    LoadingSpinner,
  ],
  templateUrl: './admin.html',
  styleUrl: './admin.css',
})
export class Admin {
  private readonly adminService = inject(AdminService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder);
  private readonly snackBar = inject(MatSnackBar);
  private readonly dialog = inject(MatDialog);

  private readonly usersResource = this.adminService.createUsersResource();
  private readonly pendingUsersResource = this.adminService.createPendingUsersResource();

  readonly users = computed(() => safeResourceValue(this.usersResource, []));
  readonly pendingUsers = computed(() => safeResourceValue(this.pendingUsersResource, []));
  readonly isLoading = this.usersResource.isLoading;
  readonly isPendingLoading = this.pendingUsersResource.isLoading;
  readonly showCreateForm = signal(false);

  readonly displayedColumns: string[] = [
    'id',
    'email',
    'is_admin',
    'is_approved',
    'created_at',
    'actions',
  ];
  readonly pendingDisplayedColumns: string[] = ['id', 'email', 'created_at', 'actions'];

  createUserForm: FormGroup;

  constructor() {
    this.createUserForm = this.fb.group({
      email: ['', [Validators.required, Validators.email]],
      password: ['', [Validators.required, Validators.minLength(8)]],
    });

    effect(() => {
      const error = this.usersResource.error();
      if (error) {
        console.error('Failed to load users', error);
        this.snackBar.open('Failed to load users', 'Close', { duration: 3000 });
      }
    });

    effect(() => {
      const error = this.pendingUsersResource.error();
      if (error) {
        console.error('Failed to load pending users', error);
        this.snackBar.open('Failed to load pending users', 'Close', { duration: 3000 });
      }
    });
  }

  approveUser(userId: number, email: string) {
    this.adminService
      .approveUser(userId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (user) => {
          updateResourceValue(this.pendingUsersResource, [], (users) =>
            users.filter((u) => u.id !== userId),
          );
          updateResourceValue(this.usersResource, [], (users) => [...users, user]);
          this.snackBar.open(`User ${email} approved successfully`, 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to approve user', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to approve user'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  rejectUser(userId: number, email: string) {
    if (!confirm(`Are you sure you want to reject and delete the pending user ${email}?`)) return;
    this.adminService
      .rejectUser(userId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          updateResourceValue(this.pendingUsersResource, [], (users) =>
            users.filter((u) => u.id !== userId),
          );
          this.snackBar.open(`User ${email} rejected and deleted`, 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to reject user', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to reject user'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  toggleCreateForm() {
    this.showCreateForm.set(!this.showCreateForm());
    if (!this.showCreateForm()) {
      this.createUserForm.reset();
    }
  }

  createUser() {
    if (!this.createUserForm.valid) return;
    const userData: UserCreateWritable = this.createUserForm.value;
    this.adminService
      .createUser(userData)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (user) => {
          updateResourceValue(this.usersResource, [], (users) => [...users, user]);
          this.snackBar.open('User created successfully', 'Close', { duration: 3000 });
          this.createUserForm.reset();
          this.showCreateForm.set(false);
        },
        error: (error: unknown) => {
          console.error('Failed to create user', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to create user'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  openEditDialog(user: UserResponse) {
    const dialogData: EditUserDialogData = { user };
    const dialogRef = this.dialog.open(EditUserDialog, {
      width: '500px',
      data: dialogData,
    });

    dialogRef
      .afterClosed()
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe((result: EditUserDialogResult | undefined) => {
        if (result) {
          this.saveEdit(user.id, result);
        }
      });
  }

  private saveEdit(userId: number, data: EditUserDialogResult) {
    this.adminService
      .updateUser(userId, data.email, data.is_admin)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: (updatedUser) => {
          updateResourceValue(this.usersResource, [], (users) =>
            users.map((u) => (u.id === userId ? updatedUser : u)),
          );
          this.snackBar.open('User updated successfully', 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to update user', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to update user'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  deleteUser(userId: number, email: string) {
    if (!confirm(`Are you sure you want to delete user ${email}?`)) return;
    this.adminService
      .deleteUser(userId)
      .pipe(takeUntilDestroyed(this.destroyRef))
      .subscribe({
        next: () => {
          updateResourceValue(this.usersResource, [], (users) =>
            users.filter((u) => u.id !== userId),
          );
          this.snackBar.open('User deleted successfully', 'Close', { duration: 3000 });
        },
        error: (error: unknown) => {
          console.error('Failed to delete user', error);
          this.snackBar.open(extractHttpErrorMessage(error, 'Failed to delete user'), 'Close', {
            duration: 5000,
          });
        },
      });
  }

  formatDate(dateString: string | null): string {
    if (!dateString) return 'N/A';
    return new Date(dateString).toLocaleString();
  }
}
