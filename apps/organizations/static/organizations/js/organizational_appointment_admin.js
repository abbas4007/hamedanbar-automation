// HMB_ORG_MEMBER_APPOINTMENT_SEARCH_V1: hidden searchable member input compatibility.
// HMB_ORG_APPOINTMENT_MEMBERS_ONLY_V2: client-side member-only appointment form.
(function () {
    "use strict";

    function rowFor(fieldName) {
        const field = document.getElementById(`id_${fieldName}`);
        return field ? field.closest(".form-row") : null;
    }

    function selectedOption(select) {
        if (!select) return null;
        if (select.selectedOptions) {
            return select.selectedOptions.length ? select.selectedOptions[0] : null;
        }
        if (select.value && select.dataset && select.dataset.memberType) {
            return {dataset: {memberType: select.dataset.memberType}};
        }
        return null;
    }

    function initAppointmentForm() {
        const association = document.getElementById("id_association");
        const position = document.getElementById("id_position");
        const member = document.getElementById("id_member_association_membership");
        const unit = document.getElementById("id_unit");
        if (!position || !member) return;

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
            const associationId = association ? association.value : "";
            const memberOption = selectedOption(member);
            const memberType = memberOption ? (memberOption.dataset.memberType || "") : "";

            Array.from(position.options).forEach((option) => {
                if (!option.value) {
                    option.hidden = false;
                    option.disabled = false;
                    return;
                }
                const associationAllowed = !associationId || option.dataset.association === associationId;
                const memberAllowed = option.dataset.allowMembers === "1";
                const permittedTypes = (option.dataset.memberTypes || "").split(",").filter(Boolean);
                const memberTypeAllowed = !memberType || permittedTypes.length === 0 || permittedTypes.includes(memberType);
                const visible = associationAllowed && memberAllowed && memberTypeAllowed;
                option.hidden = !visible;
                option.disabled = !visible;
                if (!visible && option.selected && clearInvalid) position.value = "";
            });

            const chosen = selectedOption(position);
            const isUnitScoped = !!chosen && chosen.dataset.scope === "unit";
            if (unitRow) unitRow.hidden = !isUnitScoped;
            if (!isUnitScoped && unit) unit.value = "";
            updateUnitOptions();
        }

        if (association) {
            association.addEventListener("change", function () {
                member.value = "";
                position.value = "";
                if (unit) unit.value = "";
                updatePositionOptions(false);
            });
        }
        member.addEventListener("change", function () {
            position.value = "";
            updatePositionOptions(false);
        });
        position.addEventListener("change", function () {
            updatePositionOptions(false);
        });

        updatePositionOptions(false);
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initAppointmentForm);
    } else {
        initAppointmentForm();
    }
})();
