# Employee Management Admin Workflow

This package adds a guided employee-management screen to the existing Django admin under **Organizations → Staff memberships**.

## What it supports

1. Create a new staff account, add it to the `Employees` group, create its `StaffMembership`, and assign units.
2. Use an existing active `Employees`/`Managers` account that has no staff membership in the selected association.
3. Add more unit assignments to an existing active staff membership.
4. Choose one primary unit and a primary role (`staff` or `unit_manager`).
5. Add secondary unit assignments and optionally mark selected secondary units as managed units.
6. Existing unit managers are never silently replaced. If a target unit already has a different active manager, the operation fails and the transaction rolls back.
7. Non-routable container units (such as the parent `commissions`) are not offered for staff assignment.

## Install

1. Extract the ZIP in the Django project root (the folder containing `manage.py`).
2. Run:

   ```powershell
   python .\apply_employee_admin.py
   ```

3. Run:

   ```powershell
   python manage.py check
   ```

4. Restart the development server and open **Organizations → Staff memberships**. A new button appears: **ثبت کارمند و انتساب واحدها**.

No database migration is required. The implementation uses the existing `create_staff_membership`, `assign_staff_to_unit`, and `appoint_unit_manager` services.

## Permissions

The page requires `organizations.add_staffmembership` and `organizations.add_unitassignment`. Creating a brand-new account additionally requires `accounts.add_user`. Superusers bypass these checks.

## Important behavior

- Creating a new account does not grant Django admin access (`is_staff` remains false).
- Existing accounts must be active, belong to `Employees` or `Managers`, and not have a `MemberProfile`.
- An existing account with any staff-membership history in the selected association cannot be registered as a new employee because the model has a unique association/user constraint. Use the existing-membership option for active memberships.
- A membership can have only one active primary unit. Additional units are non-primary.
- Assigning someone as manager uses the existing manager appointment service. The helper screen checks for another active manager first and refuses to replace them implicitly.
- The current `UnitAssignment` and `StaffMembership` records are never deleted.

## Backup

The installer creates `apps/organizations/admin.py.before_employee_admin.bak` before editing the admin module.
