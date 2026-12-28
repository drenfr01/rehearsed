import { Component } from '@angular/core';

import { RouterModule } from '@angular/router';
import { MatCardModule } from '@angular/material/card';
import { MatButtonModule } from '@angular/material/button';
import { MatIconModule } from '@angular/material/icon';

@Component({
  selector: 'app-user-content',
  imports: [RouterModule, MatCardModule, MatButtonModule, MatIconModule],
  templateUrl: './user-content.html',
  styleUrl: './user-content.css',
})
export class UserContent {}
