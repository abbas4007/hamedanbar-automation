(function () {
    "use strict";

    function rowFor(fieldName) {
        const field = document.getElementById(`id_${fieldName}`);
        return field ? field.closest(".form-row") : null;
    }

    function selectedOption(select) {
        return select && select.selectedOptions.length ? select.selectedOptions[0] : null;
    }

    function initAppointmentForm() {
        const personType = document.getElementById("id_person_type");
        const association = document.getElementById("id_association");
        const position = document.getElementById("id_position");
        const member = document.getElementById("id_member_association_membership");
        const staff = document.getElementById("id_staff_membership");
        const unit = document.getElementById("id_unit");

        if (!personType || !position) return;

        const memberRow = rowFor("member_association_membership");
        const staffRow = rowFor("staff_membership");
        const unitRow = rowFor("unit");

        function updateUnitOptions() {
            if (!unit) return;
            const associationId = association ? association.value : "";
            const chosenPosition = selectedOption(position);
            const allowedUnitType = chosenPosition ? (chosenPosition.dataset.unitType || "") : "";
            Array.from(unit.options).forEach((option) => {
                if (!option.value) {
                    option.hidden = false;
                    option.disabled = false;
                    return;
                }
                const associationAllowed = !associationId || option.dataset.association === associationId;
                const typeAllowed = !allowedUnitType || option.dataset.unitType === allowedUnitType;
                const visible = associationAllowed && typeAllowed;
                option.hidden = !visible;
                option.disabled = !visible;
                if (!visible && option.selected) unit.value = "";
            });
        }

        function updatePositionOptions(clearInvalid) {
            const type = personType.value;
            const associationId = association ? association.value : "";
            const memberOption = selectedOption(member);
            const memberType = memberOption ? memberOption.dataset.memberType : "";

            Array.from(position.options).forEach((option) => {
                if (!option.value) {
                    option.hidden = false;
                    option.disabled = false;
                    return;
                }

                const targetAllowed = type === "staff"
                    ? option.dataset.allowStaff === "1"
                    : option.dataset.allowMembers === "1";
                const associationAllowed = !associationId || option.dataset.association === associationId;
                const permittedTypes = (option.dataset.memberTypes || "").split(",").filter(Boolean);
                const memberTypeAllowed = type !== "member" || !memberType || permittedTypes.length === 0 || permittedTypes.includes(memberType);
                const visible = targetAllowed && associationAllowed && memberTypeAllowed;

                option.hidden = !visible;
                option.disabled = !visible;
                if (!visible && option.selected && clearInvalid) {
                    position.value = "";
                }
            });

            const chosen = selectedOption(position);
            const isUnitScoped = chosen && chosen.dataset.scope === "unit";
            if (unitRow) unitRow.hidden = !isUnitScoped;
            if (!isUnitScoped && unit) unit.value = "";
            updateUnitOptions();
        }

        function updatePersonRows(clearOpposite) {
            const isStaff = personType.value === "staff";
            if (memberRow) memberRow.hidden = isStaff;
            if (staffRow) staffRow.hidden = !isStaff;

            if (clearOpposite) {
                if (isStaff && member) member.value = "";
                if (!isStaff && staff) staff.value = "";
                position.value = "";
                if (unit) unit.value = "";
            }
            updatePositionOptions(false);
        }

        personType.addEventListener("change", function () {
            updatePersonRows(true);
        });
        if (association) {
            association.addEventListener("change", function () {
                if (member) member.value = "";
                if (staff) staff.value = "";
                position.value = "";
                if (unit) unit.value = "";
                updatePositionOptions(false);
            });
        }
        if (member) {
            member.addEventListener("change", function () {
                position.value = "";
                updatePositionOptions(false);
            });
        }
        if (staff) {
            staff.addEventListener("change", function () {
                position.value = "";
                updatePositionOptions(false);
            });
        }
        if (position) {
            position.addEventListener("change", function () {
                const chosen = selectedOption(position);
                const isUnitScoped = chosen && chosen.dataset.scope === "unit";
                if (unitRow) unitRow.hidden = !isUnitScoped;
                if (!isUnitScoped && unit) unit.value = "";
                updateUnitOptions();
            });
        }

        updatePersonRows(false);
        updatePositionOptions(false);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initAppointmentForm);
    } else {
        initAppointmentForm();
    }
})();
