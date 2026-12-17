(function () {
    "use strict";

    function rowFor(name) {
        const field = document.getElementById(`id_${name}`);
        return field ? field.closest(".form-row") : null;
    }

    function initPositionDefinitionForm() {
        const scope = document.getElementById("id_scope");
        const unitType = document.getElementById("id_unit_type");
        const allowMembers = document.getElementById("id_allow_members");
        const unitTypeRow = rowFor("unit_type");
        const memberTypesRow = rowFor("eligible_member_types");
        const memberTypeInputs = memberTypesRow
            ? memberTypesRow.querySelectorAll('input[type="checkbox"]')
            : [];

        function update() {
            const unitScoped = scope && scope.value === "unit";
            const membersAllowed = allowMembers && allowMembers.checked;

            if (unitTypeRow) unitTypeRow.hidden = !unitScoped;
            if (!unitScoped && unitType) unitType.value = "";

            if (memberTypesRow) memberTypesRow.hidden = !membersAllowed;
            if (!membersAllowed) {
                memberTypeInputs.forEach((input) => {
                    input.checked = false;
                });
            }
        }

        if (scope) scope.addEventListener("change", update);
        if (allowMembers) allowMembers.addEventListener("change", update);
        update();
    }

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", initPositionDefinitionForm);
    } else {
        initPositionDefinitionForm();
    }
})();
