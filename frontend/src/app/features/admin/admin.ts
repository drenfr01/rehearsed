import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterModule } from '@angular/router';
import { FormBuilder, ReactiveFormsModule } from '@angular/forms';
import { MatTableModule } from '@angular/material/table';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatDialogModule, MatDialog } from '@angular/material/dialog';
import { MatSnackBarModule } from '@angular/material/snack-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { UserCreateWritable, UserResponse } from '@core/api';
import { AdminService } from '@core/services/admin.service';
import { buildCreateUserForm } from '@core/utils/content-forms.util';
import { createCrudList } from '@core/utils/crud-list.util';
import { safeResourceValue, updateResourceValue } from '@core/utils/resource.util';
import { LoadingSpinner } from '@shared/loading-spinner/loading-spinner';
import { DisplayDatePipe } from '@shared/pipes/display-date.pipe';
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
    DisplayDatePipe,
  ],
  templateUrl: './admin.html',
  styleUrl: './admin.css',
})
export class Admin {
  private readonly adminService = inject(AdminService);
  private readonly destroyRef = inject(DestroyRef);
  private readonly fb = inject(FormBuilder).nonNullable;
  private readonly dialog = inject(MatDialog);

  private readonly usersResource = this.adminService.createUsersResource();
  private readonly pendingUsersResource = this.adminService.createPendingUsersResource();

  private readonly usersList = createCrudList<
    UserResponse,
    number,
    UserCreateWritable,
    EditUserDialogResult
  >({
    resource: this.usersResource,
    getId: (u) => u.id,
    entityLabel: 'User',
    loadErrorMessage: 'Failed to load users',
    extraErrorWatchers: [
      { resource: this.pendingUsersResource, message: 'Failed to load pending users' },
    ],
    create: (data) => this.adminService.createUser(data),
    update: (id, data) => this.adminService.updateUser(id, data.email, data.is_admin),
    remove: (id) => this.adminService.deleteUser(id),
  });

  readonly users = this.usersList.items;
  readonly pendingUsers = computed(() => safeResourceValue(this.pendingUsersResource, []));
  readonly isLoading = this.usersList.isLoading;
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

  readonly createUserForm = buildCreateUserForm(this.fb);

  approveUser(userId: number, email: string): void {
    this.usersList.runAction(this.adminService.approveUser(userId), {
      successMessage: `User ${email} approved successfully`,
      errorFallback: 'Failed to approve user',
      onSuccess: (approvedUser) => {
        updateResourceValue(this.pendingUsersResource, (users) =>
          users.filter((u) => u.id !== userId),
        );
        updateResourceValue(this.usersResource, (users) => {
          const exists = users.some((u) => u.id === approvedUser.id);
          return exists
            ? users.map((u) => (u.id === approvedUser.id ? approvedUser : u))
            : [...users, approvedUser];
        });
      },
    });
  }

  rejectUser(userId: number, email: string): void {
    if (!confirm(`Are you sure you want to reject and delete the pending user ${email}?`)) return;
    this.usersList.runAction(this.adminService.rejectUser(userId), {
      successMessage: `User ${email} rejected and deleted`,
      errorFallback: 'Failed to reject user',
      onSuccess: () => {
        updateResourceValue(this.pendingUsersResource, (users) =>
          users.filter((u) => u.id !== userId),
        );
        updateResourceValue(this.usersResource, (users) => users.filter((u) => u.id !== userId));
      },
    });
  }

  toggleCreateForm(): void {
    this.showCreateForm.set(!this.showCreateForm());
    if (!this.showCreateForm()) {
      this.createUserForm.reset();
    }
  }

  createUser(): void {
    if (!this.createUserForm.valid) return;
    this.usersList.create(this.createUserForm.getRawValue(), () => {
      this.createUserForm.reset();
      this.showCreateForm.set(false);
    });
  }

  openEditDialog(user: UserResponse): void {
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
          this.usersList.update(user.id, result);
        }
      });
  }

  deleteUser(userId: number, email: string): void {
    this.usersList.remove(userId, `Are you sure you want to delete user ${email}?`);
  }
}
