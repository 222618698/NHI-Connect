package za.nhiconnect.auth;

import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * Account management shared by the Admin Console (any account) and the clinic portal (its own facility's staff only).
 * Callers decide who may act on which account; this class applies the rules every account change must follow and
 * writes the audit trail.
 */
@Service
public class AccountService {

    /** Roles a clinic account may create and manage at its own facility (never administrators). */
    public static final List<String> CLINIC_MANAGED_ROLES = List.of(CurrentUser.CLINIC, CurrentUser.CLINICIAN);

    private final JdbcTemplate jdbc;
    private final AuthService auth;
    private final AuditService audit;

    public AccountService(JdbcTemplate jdbc, AuthService auth, AuditService audit) {
        this.jdbc = jdbc;
        this.auth = auth;
        this.audit = audit;
    }

    /** True if a clinic account at {@code clinicFacility} may manage an account with this role and facility. */
    public static boolean clinicMayManage(UUID clinicFacility, UUID targetFacility, String targetRole) {
        return clinicFacility != null && clinicFacility.equals(targetFacility) && CLINIC_MANAGED_ROLES.contains(targetRole);
    }

    /** Creates an account and returns its id. {@code role} must already be validated; facility is null only for admins. */
    public UUID create(CurrentUser actor, String username, String fullName, String password, String role, UUID facilityId) {
        String name = username.trim().toLowerCase();
        Integer clash = jdbc.queryForObject("SELECT count(*) FROM app_user WHERE username = ?", Integer.class, name);
        if (clash != null && clash > 0) throw new ResponseStatusException(HttpStatus.CONFLICT, "That username is already taken.");

        UUID id = UUID.randomUUID();
        jdbc.update("INSERT INTO app_user (user_id, username, password_hash, full_name, role, facility_id) VALUES (?, ?, ?, ?, ?, ?)",
                id, name, auth.hash(password), fullName.trim(), role, facilityId);
        String facilityName = facilityId == null ? null
                : jdbc.queryForObject("SELECT name FROM hospital_facility WHERE facility_id = ?", String.class, facilityId);
        audit.log(actor, "USER_CREATED", null,
                fullName.trim() + " (" + name + ", " + role.toLowerCase() + (facilityName != null ? ", " + facilityName : "") + ")",
                AuditService.SUCCESS);
        return id;
    }

    public void setActive(CurrentUser actor, UUID userId, boolean active) {
        if (actor.id().equals(userId) && !active) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "You can't disable your own account.");
        }
        int updated = jdbc.update("UPDATE app_user SET active = ? WHERE user_id = ?", active, userId);
        if (updated == 0) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Account not found.");
        if (!active) auth.endAllSessions(userId);
        Map<String, Object> u = jdbc.queryForMap("SELECT username, full_name FROM app_user WHERE user_id = ?", userId);
        audit.log(actor, active ? "USER_ENABLED" : "USER_DISABLED", null,
                u.get("full_name") + " (" + u.get("username") + ")", AuditService.SUCCESS);
    }

    /** Replaces the password, signs the user out everywhere and lifts any sign-in lock-out (DEF-013). */
    public void resetPassword(CurrentUser actor, UUID userId, String password) {
        int updated = jdbc.update("UPDATE app_user SET password_hash = ? WHERE user_id = ?", auth.hash(password), userId);
        if (updated == 0) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Account not found.");
        auth.endAllSessions(userId);
        String username = jdbc.queryForObject("SELECT username FROM app_user WHERE user_id = ?", String.class, userId);
        auth.clearSignInLock(username);
        audit.log(actor, "PASSWORD_RESET", null, "Account: " + username, AuditService.SUCCESS);
    }

    /**
     * For the clinic portal: throws 404 unless the account belongs to the clinic's own facility and is a clinic or
     * clinician account. 404 rather than 403, so other facilities' accounts are not revealed.
     */
    public void requireClinicManaged(CurrentUser clinic, UUID userId) {
        var rows = jdbc.queryForList("SELECT facility_id, role FROM app_user WHERE user_id = ?", userId);
        if (rows.isEmpty() || !clinicMayManage(clinic.facilityId(), (UUID) rows.get(0).get("facility_id"), (String) rows.get(0).get("role"))) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Account not found at your clinic.");
        }
    }
}
