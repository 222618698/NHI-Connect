package za.nhiconnect.auth;

import org.junit.jupiter.api.Test;

import java.util.UUID;

import static org.junit.jupiter.api.Assertions.*;

/** REQ-012: a clinic manages its own facility's clinician and clinic-staff accounts, nothing else. */
class ClinicStaffRuleTest {

    private static final UUID OWN = UUID.fromString("11111111-0000-0000-0000-000000000001");
    private static final UUID OTHER = UUID.fromString("11111111-0000-0000-0000-000000000003");

    @Test
    void clinicManagesItsOwnCliniciansAndClinicStaff() {
        assertTrue(AccountService.clinicMayManage(OWN, OWN, CurrentUser.CLINICIAN));
        assertTrue(AccountService.clinicMayManage(OWN, OWN, CurrentUser.CLINIC));
    }

    @Test
    void clinicCannotManageAdministratorsOrOtherFacilities() {
        assertFalse(AccountService.clinicMayManage(OWN, null, CurrentUser.ADMIN), "administrator account");
        assertFalse(AccountService.clinicMayManage(OWN, OWN, CurrentUser.ADMIN), "administrator role even if linked to the clinic");
        assertFalse(AccountService.clinicMayManage(OWN, OTHER, CurrentUser.CLINICIAN), "another facility's clinician");
        assertFalse(AccountService.clinicMayManage(null, null, CurrentUser.CLINICIAN), "clinic account without a facility");
    }
}
