// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/firmware/hardware_configuration_runtime.cpp
// @req SR-DEP-001
// @req SR-HARDWARE-CONFIG-MATERIALIZATION-001

#include "hardware_configuration_runtime.hpp"

#if defined(JIHAD_HAS_HARDWARE_CONFIGURATION)
#include "hardware_configuration.generated.hpp"
#endif

namespace jihad::firmware {
namespace {

constexpr HardwareConfigurationValidationResult result(
    HardwareConfigurationValidationCode code,
    HardwareConfigurationTable table = HardwareConfigurationTable::None,
    std::size_t index = 0U) noexcept
{
    return {code, table, index};
}

bool is_ascii_alnum(char value) noexcept {
    return (value >= 'A' && value <= 'Z')
        || (value >= 'a' && value <= 'z')
        || (value >= '0' && value <= '9');
}

bool is_canonical_id_char(char value) noexcept {
    return is_ascii_alnum(value)
        || value == '.'
        || value == '_'
        || value == '+'
        || value == ':'
        || value == '/'
        || value == '-';
}

std::size_t bounded_length(const char* value,
                           std::size_t maximum) noexcept
{
    if (value == nullptr) {
        return maximum + 1U;
    }
    for (std::size_t index = 0U; index <= maximum; ++index) {
        if (value[index] == '\0') {
            return index;
        }
    }
    return maximum + 1U;
}

bool bounded_equals(const char* lhs, const char* rhs,
                    std::size_t maximum) noexcept
{
    if (lhs == nullptr || rhs == nullptr) {
        return false;
    }
    for (std::size_t index = 0U; index <= maximum; ++index) {
        if (lhs[index] != rhs[index]) {
            return false;
        }
        if (lhs[index] == '\0') {
            return true;
        }
    }
    return false;
}

int bounded_compare(const char* lhs, const char* rhs,
                    std::size_t maximum) noexcept
{
    if (lhs == nullptr) {
        return rhs == nullptr ? 0 : -1;
    }
    if (rhs == nullptr) {
        return 1;
    }
    for (std::size_t index = 0U; index <= maximum; ++index) {
        const auto left = static_cast<unsigned char>(lhs[index]);
        const auto right = static_cast<unsigned char>(rhs[index]);
        if (left < right) {
            return -1;
        }
        if (left > right) {
            return 1;
        }
        if (left == 0U) {
            return 0;
        }
    }
    return 0;
}

bool has_prefix(const char* value, const char* prefix,
                std::size_t maximum) noexcept
{
    if (value == nullptr || prefix == nullptr) {
        return false;
    }
    for (std::size_t index = 0U; index <= maximum; ++index) {
        if (prefix[index] == '\0') {
            return true;
        }
        if (value[index] != prefix[index] || value[index] == '\0') {
            return false;
        }
    }
    return false;
}

bool contains_segment_escape(const char* value,
                             std::size_t length) noexcept
{
    for (std::size_t index = 0U; index + 3U < length; ++index) {
        if (value[index] == '/' && value[index + 1U] == '.'
            && value[index + 2U] == '.' && value[index + 3U] == '/') {
            return true;
        }
    }
    return length >= 3U
        && value[length - 3U] == '/'
        && value[length - 2U] == '.'
        && value[length - 1U] == '.';
}

bool valid_canonical_id(const char* value, const char* name_space) noexcept {
    const std::size_t length =
        bounded_length(value, kHardwareConfigurationMaxIdBytes);
    const std::size_t prefix_length =
        bounded_length(name_space, kHardwareConfigurationMaxIdBytes);
    if (length == 0U || length > kHardwareConfigurationMaxIdBytes
        || prefix_length == 0U
        || prefix_length >= kHardwareConfigurationMaxIdBytes
        || !has_prefix(value, name_space, kHardwareConfigurationMaxIdBytes)
        || value[prefix_length] != '/'
        || prefix_length + 1U >= length
        || !is_ascii_alnum(value[prefix_length + 1U])) {
        return false;
    }
    for (std::size_t index = prefix_length + 1U; index < length; ++index) {
        if (!is_canonical_id_char(value[index])) {
            return false;
        }
        if (value[index] == '/' && index + 1U < length
            && value[index + 1U] == '/') {
            return false;
        }
    }
    return !contains_segment_escape(value, length);
}

bool valid_token(const char* value, std::size_t maximum) noexcept {
    const std::size_t length = bounded_length(value, maximum);
    if (length == 0U || length > maximum || !is_ascii_alnum(value[0])) {
        return false;
    }
    for (std::size_t index = 1U; index < length; ++index) {
        const char ch = value[index];
        if (!is_canonical_id_char(ch) || ch == '/') {
            return false;
        }
    }
    return true;
}

bool valid_binding(const char* value, std::size_t maximum) noexcept {
    const std::size_t length = bounded_length(value, maximum);
    if (length == 0U || length > maximum) {
        return false;
    }
    for (std::size_t index = 0U; index < length; ++index) {
        const auto ch = static_cast<unsigned char>(value[index]);
        if (ch < 0x20U || ch > 0x7eU) {
            return false;
        }
    }
    return true;
}

bool nullable_equals(const char* lhs, const char* rhs,
                     std::size_t maximum) noexcept
{
    if (lhs == nullptr || rhs == nullptr) {
        return lhs == rhs;
    }
    return bounded_equals(lhs, rhs, maximum);
}

bool supported_transport(const char* value) noexcept {
    constexpr const char* kTransports[] = {
        "adc", "can", "dshot", "ethernet", "fdcan", "gpio",
        "i2c", "pwm", "smbus", "spi", "uart",
    };
    for (const char* transport : kTransports) {
        if (bounded_equals(value, transport, 16U)) {
            return true;
        }
    }
    return false;
}

bool parse_unsigned(const char* value, std::uint32_t& parsed) noexcept {
    const std::size_t length = bounded_length(value, 64U);
    if (length == 0U || length > 64U) {
        return false;
    }
    std::size_t index = 0U;
    std::uint32_t base = 10U;
    if (length > 2U && value[0] == '0'
        && (value[1] == 'x' || value[1] == 'X')) {
        base = 16U;
        index = 2U;
    }
    if (index == length) {
        return false;
    }
    std::uint32_t accumulator = 0U;
    for (; index < length; ++index) {
        const char ch = value[index];
        std::uint32_t digit = 0U;
        if (ch >= '0' && ch <= '9') {
            digit = static_cast<std::uint32_t>(ch - '0');
        } else if (base == 16U && ch >= 'a' && ch <= 'f') {
            digit = static_cast<std::uint32_t>(ch - 'a') + 10U;
        } else if (base == 16U && ch >= 'A' && ch <= 'F') {
            digit = static_cast<std::uint32_t>(ch - 'A') + 10U;
        } else {
            return false;
        }
        if (digit >= base
            || accumulator > ((0xffffffffU - digit) / base)) {
            return false;
        }
        accumulator = (accumulator * base) + digit;
    }
    parsed = accumulator;
    return true;
}

bool valid_assignment_address(const char* transport,
                              const char* address_or_node) noexcept
{
    const bool is_i2c = bounded_equals(transport, "i2c", 16U)
        || bounded_equals(transport, "smbus", 16U);
    const bool is_can = bounded_equals(transport, "can", 16U)
        || bounded_equals(transport, "fdcan", 16U);
    if (!is_i2c && !is_can) {
        return address_or_node == nullptr
            || valid_token(address_or_node, 64U);
    }
    if (address_or_node == nullptr) {
        return !is_i2c;
    }
    std::uint32_t parsed = 0U;
    if (!parse_unsigned(address_or_node, parsed)) {
        return false;
    }
    return is_i2c ? parsed >= 0x08U && parsed <= 0x77U
                  : parsed <= 127U;
}

bool valid_digest(const char* value) noexcept {
    constexpr std::size_t kDigestBytes = 64U;
    if (bounded_length(value, kDigestBytes) != kDigestBytes) {
        return false;
    }
    for (std::size_t index = 0U; index < kDigestBytes; ++index) {
        const char ch = value[index];
        if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) {
            return false;
        }
    }
    return true;
}

bool endpoint_matches_board(const char* endpoint_id,
                            const char* board_id) noexcept
{
    constexpr char kEndpointPrefix[] = "endpoint/";
    constexpr char kBoardPrefix[] = "board/";
    if (!has_prefix(endpoint_id, kEndpointPrefix,
                    kHardwareConfigurationMaxIdBytes)
        || !has_prefix(board_id, kBoardPrefix,
                       kHardwareConfigurationMaxIdBytes)) {
        return false;
    }
    constexpr std::size_t kEndpointPrefixBytes = sizeof(kEndpointPrefix) - 1U;
    constexpr std::size_t kBoardPrefixBytes = sizeof(kBoardPrefix) - 1U;
    for (std::size_t index = 0U;
         index < kHardwareConfigurationMaxIdBytes; ++index) {
        const char board_char = board_id[kBoardPrefixBytes + index];
        const char endpoint_char = endpoint_id[kEndpointPrefixBytes + index];
        if (board_char == '\0') {
            return endpoint_char == '/';
        }
        if (endpoint_char != board_char || endpoint_char == '\0') {
            return false;
        }
    }
    return false;
}

HardwareConfigurationValidationResult validate_table(
    const HardwareConfigurationStringTable& table,
    std::size_t maximum_count,
    const char* name_space,
    HardwareConfigurationTable kind,
    const char* board_id) noexcept
{
    if (table.count > maximum_count) {
        return result(HardwareConfigurationValidationCode::TableTooLarge,
                      kind, table.count);
    }
    if (table.count > 0U && table.values == nullptr) {
        return result(HardwareConfigurationValidationCode::NullTable, kind);
    }
    for (std::size_t index = 0U; index < table.count; ++index) {
        const char* value = table.values[index];
        if (!valid_canonical_id(value, name_space)) {
            return result(HardwareConfigurationValidationCode::InvalidIdentifier,
                          kind, index);
        }
        if (index > 0U
            && bounded_compare(table.values[index - 1U], value,
                               kHardwareConfigurationMaxIdBytes) >= 0) {
            return result(
                HardwareConfigurationValidationCode::NonCanonicalTableOrder,
                kind, index);
        }
        if (kind == HardwareConfigurationTable::Endpoints
            && !endpoint_matches_board(value, board_id)) {
            return result(
                HardwareConfigurationValidationCode::EndpointBoardMismatch,
                kind, index);
        }
    }
    return result(HardwareConfigurationValidationCode::Ready);
}

bool table_contains(const HardwareConfigurationStringTable& table,
                    const char* value) noexcept;

const HardwareConfigurationAssignmentView* find_assignment(
    const HardwareConfigurationAssignmentTable& table,
    const char* endpoint_id) noexcept
{
    if (endpoint_id == nullptr || table.values == nullptr || table.count == 0U) {
        return nullptr;
    }
    std::size_t begin = 0U;
    std::size_t end = table.count;
    while (begin < end) {
        const std::size_t middle = begin + ((end - begin) / 2U);
        const int comparison = bounded_compare(
            table.values[middle].board_endpoint_id, endpoint_id,
            kHardwareConfigurationMaxIdBytes);
        if (comparison < 0) {
            begin = middle + 1U;
        } else {
            end = middle;
        }
    }
    if (begin >= table.count
        || !bounded_equals(table.values[begin].board_endpoint_id, endpoint_id,
                           kHardwareConfigurationMaxIdBytes)) {
        return nullptr;
    }
    return &table.values[begin];
}

HardwareConfigurationValidationResult validate_assignment_pins(
    const HardwareConfigurationStringTable& pins,
    std::size_t assignment_index) noexcept
{
    if (pins.count > kHardwareConfigurationMaxPinsPerAssignment) {
        return result(HardwareConfigurationValidationCode::TableTooLarge,
                      HardwareConfigurationTable::AssignmentPins,
                      assignment_index);
    }
    if (pins.count > 0U && pins.values == nullptr) {
        return result(HardwareConfigurationValidationCode::NullTable,
                      HardwareConfigurationTable::AssignmentPins,
                      assignment_index);
    }
    for (std::size_t index = 0U; index < pins.count; ++index) {
        if (!valid_binding(pins.values[index], kHardwareConfigurationMaxIdBytes)) {
            return result(HardwareConfigurationValidationCode::InvalidAssignment,
                          HardwareConfigurationTable::AssignmentPins,
                          assignment_index);
        }
        if (index > 0U
            && bounded_compare(pins.values[index - 1U], pins.values[index],
                               kHardwareConfigurationMaxIdBytes) >= 0) {
            return result(
                HardwareConfigurationValidationCode::NonCanonicalTableOrder,
                HardwareConfigurationTable::AssignmentPins,
                assignment_index);
        }
    }
    return result(HardwareConfigurationValidationCode::Ready);
}

bool assignment_uses(const HardwareConfigurationAssignmentTable& assignments,
                     const char* value,
                     HardwareConfigurationTable kind) noexcept
{
    for (std::size_t index = 0U; index < assignments.count; ++index) {
        const auto& assignment = assignments.values[index];
        const char* candidate = nullptr;
        if (kind == HardwareConfigurationTable::Drivers) {
            candidate = assignment.driver_id;
        } else if (kind == HardwareConfigurationTable::Protocols) {
            candidate = assignment.application_protocol_id;
        } else if (kind == HardwareConfigurationTable::Endpoints) {
            candidate = assignment.board_endpoint_id;
        }
        if (candidate != nullptr
            && bounded_equals(candidate, value,
                              kHardwareConfigurationMaxIdBytes)) {
            return true;
        }
    }
    return false;
}

HardwareConfigurationValidationResult validate_assignments(
    const HardwareConfigurationManifestView& manifest) noexcept
{
    const auto& assignments = manifest.assignments;
    if (assignments.count > kHardwareConfigurationMaxAssignments) {
        return result(HardwareConfigurationValidationCode::TableTooLarge,
                      HardwareConfigurationTable::Assignments,
                      assignments.count);
    }
    if (assignments.count == 0U) {
        return result(HardwareConfigurationValidationCode::InvalidAssignment,
                      HardwareConfigurationTable::Assignments);
    }
    if (assignments.count > 0U && assignments.values == nullptr) {
        return result(HardwareConfigurationValidationCode::NullTable,
                      HardwareConfigurationTable::Assignments);
    }
    for (std::size_t index = 0U; index < assignments.count; ++index) {
        const auto& assignment = assignments.values[index];
        if (!valid_token(assignment.component_instance_id,
                         kHardwareConfigurationMaxInstanceIdBytes)
            || !valid_canonical_id(assignment.driver_id, "driver")
            || !valid_canonical_id(assignment.board_endpoint_id, "endpoint")
            || !endpoint_matches_board(assignment.board_endpoint_id,
                                       manifest.board_component_id)
            || !valid_token(assignment.transport, 16U)
            || !supported_transport(assignment.transport)
            || !valid_binding(assignment.bus_instance, 64U)
            || !valid_assignment_address(assignment.transport,
                                         assignment.address_or_node)
            || (assignment.application_protocol_id != nullptr
                && !valid_canonical_id(assignment.application_protocol_id,
                                       "protocol"))
            || (assignment.power_rail_id != nullptr
                && !valid_canonical_id(assignment.power_rail_id, "rail"))
            || (assignment.connector_id != nullptr
                && !valid_token(assignment.connector_id,
                                kHardwareConfigurationMaxIdBytes))) {
            return result(HardwareConfigurationValidationCode::InvalidAssignment,
                          HardwareConfigurationTable::Assignments, index);
        }
        if (index > 0U
            && bounded_compare(assignments.values[index - 1U].board_endpoint_id,
                               assignment.board_endpoint_id,
                               kHardwareConfigurationMaxIdBytes) >= 0) {
            return result(
                HardwareConfigurationValidationCode::NonCanonicalTableOrder,
                HardwareConfigurationTable::Assignments, index);
        }
        const auto pins = validate_assignment_pins(assignment.pin_aliases, index);
        if (!pins.is_ready()) {
            return pins;
        }
        if (!table_contains(manifest.driver_ids, assignment.driver_id)
            || !table_contains(manifest.endpoint_ids,
                               assignment.board_endpoint_id)
            || (assignment.application_protocol_id != nullptr
                && !table_contains(manifest.protocol_ids,
                                   assignment.application_protocol_id))) {
            return result(
                HardwareConfigurationValidationCode::AssignmentSetMismatch,
                HardwareConfigurationTable::Assignments, index);
        }
    }

    const struct AggregateContract final {
        const HardwareConfigurationStringTable* table;
        HardwareConfigurationTable kind;
    } aggregates[] = {
        {&manifest.driver_ids, HardwareConfigurationTable::Drivers},
        {&manifest.protocol_ids, HardwareConfigurationTable::Protocols},
        {&manifest.endpoint_ids, HardwareConfigurationTable::Endpoints},
    };
    for (const auto& aggregate : aggregates) {
        for (std::size_t index = 0U; index < aggregate.table->count; ++index) {
            if (!assignment_uses(assignments, aggregate.table->values[index],
                                 aggregate.kind)) {
                return result(
                    HardwareConfigurationValidationCode::AssignmentSetMismatch,
                    aggregate.kind, index);
            }
        }
    }
    return result(HardwareConfigurationValidationCode::Ready);
}

bool table_contains(const HardwareConfigurationStringTable& table,
                    const char* value) noexcept
{
    if (value == nullptr || table.values == nullptr || table.count == 0U) {
        return false;
    }
    std::size_t begin = 0U;
    std::size_t end = table.count;
    while (begin < end) {
        const std::size_t middle = begin + ((end - begin) / 2U);
        const int comparison = bounded_compare(
            table.values[middle], value, kHardwareConfigurationMaxIdBytes);
        if (comparison < 0) {
            begin = middle + 1U;
        } else {
            end = middle;
        }
    }
    return begin < table.count
        && bounded_equals(table.values[begin], value,
                          kHardwareConfigurationMaxIdBytes);
}

#if !defined(JIHAD_HAS_HARDWARE_CONFIGURATION)
constexpr HardwareConfigurationManifestView kUnavailableConfiguration{
    false,
    nullptr,
    0U,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
    nullptr,
    0U,
    {nullptr, 0U},
    {nullptr, 0U},
    {nullptr, 0U},
    {nullptr, 0U},
    {nullptr, 0U},
};
#endif

HardwareConfigurationValidationResult validate_authored_configuration(
    const HardwareConfigurationManifestView& manifest,
    const char* expected_board_id,
    const char* expected_board_profile,
    const char* expected_configuration_purpose) noexcept
{
    if (!manifest.available) {
        return result(
            HardwareConfigurationValidationCode::GeneratedConfigurationUnavailable);
    }
    if (manifest.configuration_id == nullptr
        || manifest.configuration_sha256 == nullptr
        || manifest.catalog_snapshot_sha256 == nullptr
        || manifest.topology_fingerprint == nullptr
        || manifest.board_component_id == nullptr
        || manifest.board_profile == nullptr
        || manifest.configuration_purpose == nullptr
        || manifest.manifest_json == nullptr
        || expected_board_id == nullptr
        || expected_board_profile == nullptr
        || expected_configuration_purpose == nullptr) {
        return result(HardwareConfigurationValidationCode::NullRequiredField);
    }
    if (!valid_token(manifest.configuration_id,
                     kHardwareConfigurationMaxInstanceIdBytes)) {
        return result(HardwareConfigurationValidationCode::InvalidConfigurationId);
    }
    if (manifest.configuration_version == 0U) {
        return result(
            HardwareConfigurationValidationCode::InvalidConfigurationVersion);
    }
    if (!valid_digest(manifest.configuration_sha256)
        || !valid_digest(manifest.catalog_snapshot_sha256)
        || !valid_digest(manifest.topology_fingerprint)) {
        return result(HardwareConfigurationValidationCode::InvalidDigest);
    }
    if (!valid_canonical_id(manifest.board_component_id, "board")) {
        return result(HardwareConfigurationValidationCode::InvalidBoardId);
    }
    if (!bounded_equals(manifest.board_component_id, expected_board_id,
                        kHardwareConfigurationMaxIdBytes)) {
        return result(HardwareConfigurationValidationCode::BoardMismatch);
    }
    if (!valid_token(manifest.board_profile, 16U)
        || !bounded_equals(manifest.board_profile, expected_board_profile, 16U)) {
        return result(HardwareConfigurationValidationCode::ProfileMismatch);
    }
    if (manifest.board_variant_id != nullptr
        && !valid_token(manifest.board_variant_id, 64U)) {
        return result(HardwareConfigurationValidationCode::InvalidBoardVariant);
    }
    if ((!bounded_equals(manifest.configuration_purpose, "flight", 32U)
         && !bounded_equals(manifest.configuration_purpose,
                            "hardware_preflight", 32U))) {
        return result(HardwareConfigurationValidationCode::InvalidPurpose);
    }
    if (!bounded_equals(manifest.configuration_purpose,
                        expected_configuration_purpose, 32U)) {
        return result(HardwareConfigurationValidationCode::PurposeMismatch);
    }
    if (manifest.manifest_json_size == 0U
        || manifest.manifest_json_size >
            kHardwareConfigurationMaxManifestBytes) {
        return result(HardwareConfigurationValidationCode::InvalidManifestPayload);
    }

    const struct TableContract final {
        const HardwareConfigurationStringTable* table;
        std::size_t maximum;
        const char* name_space;
        HardwareConfigurationTable kind;
    } contracts[] = {
        {&manifest.component_ids, kHardwareConfigurationMaxComponents,
         "component", HardwareConfigurationTable::Components},
        {&manifest.driver_ids, kHardwareConfigurationMaxAssignments,
         "driver", HardwareConfigurationTable::Drivers},
        {&manifest.protocol_ids, kHardwareConfigurationMaxAssignments,
         "protocol", HardwareConfigurationTable::Protocols},
        {&manifest.endpoint_ids, kHardwareConfigurationMaxAssignments,
         "endpoint", HardwareConfigurationTable::Endpoints},
    };
    for (const auto& contract : contracts) {
        const auto checked = validate_table(
            *contract.table, contract.maximum, contract.name_space,
            contract.kind, manifest.board_component_id);
        if (!checked.is_ready()) {
            return checked;
        }
    }
    return validate_assignments(manifest);
}

}  // namespace

HardwareConfigurationSelection::HardwareConfigurationSelection(
    const HardwareConfigurationManifestView* manifest,
    HardwareConfigurationValidationResult validation) noexcept
    : manifest_(manifest),
      validation_(manifest == nullptr && validation.is_ready()
          ? result(HardwareConfigurationValidationCode::NullRequiredField)
          : validation)
{}

bool HardwareConfigurationSelection::selects_component(
    const char* component_id) const noexcept
{
    return component_id != nullptr
        && is_authored()
        && table_contains(manifest_->component_ids, component_id);
}

bool HardwareConfigurationSelection::selects_driver(
    const char* driver_id) const noexcept
{
    return driver_id != nullptr
        && is_authored()
        && table_contains(manifest_->driver_ids, driver_id);
}

bool HardwareConfigurationSelection::selects_protocol(
    const char* protocol_id) const noexcept
{
    return protocol_id != nullptr
        && is_authored()
        && table_contains(manifest_->protocol_ids, protocol_id);
}

bool HardwareConfigurationSelection::selects_endpoint(
    const char* endpoint_id) const noexcept
{
    return endpoint_id != nullptr
        && is_authored()
        && table_contains(manifest_->endpoint_ids, endpoint_id);
}

bool HardwareConfigurationSelection::selects_driver_endpoint(
    const char* driver_id, const char* endpoint_id) const noexcept
{
    if (driver_id == nullptr || endpoint_id == nullptr) {
        return false;
    }
    const auto* assignment = assignment_for_endpoint(endpoint_id);
    return assignment != nullptr
        && bounded_equals(assignment->driver_id, driver_id,
                          kHardwareConfigurationMaxIdBytes);
}

const HardwareConfigurationAssignmentView*
HardwareConfigurationSelection::assignment_for_endpoint(
    const char* endpoint_id) const noexcept
{
    return is_authored()
        ? find_assignment(manifest_->assignments, endpoint_id)
        : nullptr;
}

bool HardwareConfigurationSelection::copy_component_instance_id(
    const char* endpoint_id,
    char* destination,
    std::size_t destination_size) const noexcept
{
    if (destination == nullptr || destination_size == 0U) {
        return false;
    }
    destination[0] = '\0';
    const auto* assignment = assignment_for_endpoint(endpoint_id);
    if (assignment == nullptr) {
        return false;
    }
    const std::size_t copy_limit = destination_size - 1U;
    for (std::size_t index = 0U;
         index <= kHardwareConfigurationMaxInstanceIdBytes; ++index) {
        const char value = assignment->component_instance_id[index];
        if (value == '\0') {
            if (index > copy_limit) {
                destination[copy_limit] = '\0';
                return false;
            }
            destination[index] = '\0';
            return true;
        }
        if (index >= copy_limit) {
            destination[copy_limit] = '\0';
            return false;
        }
        destination[index] = value;
    }
    destination[copy_limit] = '\0';
    return false;
}

HardwareConfigurationAssignmentMatch
HardwareConfigurationSelection::match_assignment(
    const HardwareConfigurationAssignmentSpec& spec) const noexcept
{
    if (spec.driver_id == nullptr || spec.board_endpoint_id == nullptr
        || spec.transport == nullptr || spec.bus_instance == nullptr
        || (spec.pin_aliases.count > 0U
            && spec.pin_aliases.values == nullptr)) {
        return HardwareConfigurationAssignmentMatch::InvalidConfiguration;
    }
    if (!is_authored()) {
        return HardwareConfigurationAssignmentMatch::InvalidConfiguration;
    }
    const auto* assignment = assignment_for_endpoint(spec.board_endpoint_id);
    if (assignment == nullptr) {
        return HardwareConfigurationAssignmentMatch::NotSelected;
    }
    if (!bounded_equals(assignment->driver_id, spec.driver_id,
                        kHardwareConfigurationMaxIdBytes)
        || !bounded_equals(assignment->transport, spec.transport, 16U)
        || !bounded_equals(assignment->bus_instance, spec.bus_instance, 64U)
        || !nullable_equals(assignment->address_or_node,
                            spec.address_or_node, 64U)
        || !nullable_equals(assignment->application_protocol_id,
                            spec.application_protocol_id,
                            kHardwareConfigurationMaxIdBytes)
        || assignment->pin_aliases.count != spec.pin_aliases.count
        || (spec.pin_aliases.count > 0U
            && spec.pin_aliases.values == nullptr)) {
        return HardwareConfigurationAssignmentMatch::TupleMismatch;
    }
    for (std::size_t index = 0U; index < spec.pin_aliases.count; ++index) {
        if (!bounded_equals(assignment->pin_aliases.values[index],
                            spec.pin_aliases.values[index],
                            kHardwareConfigurationMaxIdBytes)) {
            return HardwareConfigurationAssignmentMatch::TupleMismatch;
        }
    }
    return HardwareConfigurationAssignmentMatch::Matched;
}

bool HardwareConfigurationSelection::all_authored_assignments_consumed(
    const HardwareConfigurationAssignmentSpec* const* supported_specs,
    std::size_t supported_spec_count) const noexcept
{
    if (!is_authored()
        || supported_spec_count > kHardwareConfigurationMaxAssignments
        || (supported_spec_count > 0U && supported_specs == nullptr)) {
        return false;
    }
    for (std::size_t spec_index = 0U;
         spec_index < supported_spec_count;
         ++spec_index) {
        if (supported_specs[spec_index] == nullptr
            || supported_specs[spec_index]->board_endpoint_id == nullptr) {
            return false;
        }
    }
    for (std::size_t assignment_index = 0U;
         assignment_index < manifest_->assignments.count;
         ++assignment_index) {
        const auto& assignment = manifest_->assignments.values[assignment_index];
        bool consumed = false;
        bool endpoint_supported = false;
        for (std::size_t spec_index = 0U;
             spec_index < supported_spec_count;
             ++spec_index) {
            const auto* spec = supported_specs[spec_index];
            if (bounded_equals(spec->board_endpoint_id,
                               assignment.board_endpoint_id,
                               kHardwareConfigurationMaxIdBytes)) {
                endpoint_supported = true;
                if (match_assignment(*spec)
                    == HardwareConfigurationAssignmentMatch::Matched) {
                    consumed = true;
                    break;
                }
            }
        }
        if (!endpoint_supported || !consumed) {
            return false;
        }
    }
    return true;
}

const HardwareConfigurationManifestView& active_hardware_configuration() noexcept {
#if defined(JIHAD_HAS_HARDWARE_CONFIGURATION)
    return jihad_hardware_configuration_manifest;
#else
    return kUnavailableConfiguration;
#endif
}

bool hardware_configuration_available() noexcept {
    return active_hardware_configuration().available;
}

HardwareConfigurationSelection resolve_hardware_configuration(
    const HardwareConfigurationManifestView& manifest,
    const char* expected_board_id,
    const char* expected_board_profile,
    const char* expected_configuration_purpose) noexcept
{
    return HardwareConfigurationSelection{
        &manifest,
        validate_authored_configuration(
            manifest, expected_board_id, expected_board_profile,
            expected_configuration_purpose)};
}

HardwareConfigurationSelection active_hardware_configuration_selection(
    const char* expected_board_id,
    const char* expected_board_profile,
    const char* expected_configuration_purpose) noexcept
{
#if defined(JIHAD_HAS_HARDWARE_CONFIGURATION)
    return resolve_hardware_configuration(
        active_hardware_configuration(), expected_board_id,
        expected_board_profile, expected_configuration_purpose);
#else
    (void)expected_board_id;
    (void)expected_board_profile;
    (void)expected_configuration_purpose;
    return HardwareConfigurationSelection{
        &active_hardware_configuration(),
        result(HardwareConfigurationValidationCode::NoGeneratedConfiguration)};
#endif
}

}  // namespace jihad::firmware
