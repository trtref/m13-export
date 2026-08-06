// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// @req SR-FLIGHT-PACKAGE-002

#include "jihad/runtime/flight_package_semantic_adapter.hpp"

#include <cmath>
#include <cstring>

namespace jihad::runtime {
namespace {

FlightPackageSemanticStatus set_report(
    FlightPackageSemanticReport* report,
    FlightPackageSemanticStatus status,
    const char* field,
    const char* reason,
    std::size_t offset) noexcept {
    if (report != nullptr) {
        report->status = status;
        report->field = field;
        report->reason = reason;
        report->byte_offset = offset;
    }
    return status;
}

bool text_equal(const char* left, const char* right) noexcept {
    return left != nullptr && right != nullptr && std::strcmp(left, right) == 0;
}

bool json_space(std::uint8_t value) noexcept {
    return value == static_cast<std::uint8_t>(' ') ||
           value == static_cast<std::uint8_t>('\t') ||
           value == static_cast<std::uint8_t>('\r') ||
           value == static_cast<std::uint8_t>('\n');
}

bool bytes_match(
    const std::uint8_t* data,
    std::size_t length,
    std::size_t offset,
    const char* literal,
    std::size_t literal_length) noexcept {
    if (data == nullptr || literal == nullptr || offset > length ||
        literal_length > length - offset) {
        return false;
    }
    for (std::size_t index = 0u; index < literal_length; ++index) {
        if (data[offset + index] !=
            static_cast<std::uint8_t>(literal[index])) {
            return false;
        }
    }
    return true;
}

// Historical JEXE bodies are never deserialized. The verified wire body is
// scanned only for its schema marker, with every read bounded by payload_size.
// A match still returns ContainedSchema, so no body value can become authority.
bool contains_flight_execution_v2_marker(
    const std::uint8_t* data,
    std::size_t length) noexcept {
    static constexpr char kSchemaKey[] = "\"schema_version\"";
    static constexpr char kSchemaValue[] =
        "\"m13.flight-execution-package.v2\"";
    constexpr std::size_t kKeyLength = sizeof(kSchemaKey) - 1u;
    constexpr std::size_t kValueLength = sizeof(kSchemaValue) - 1u;

    if (data == nullptr || length < kKeyLength + kValueLength + 1u) {
        return false;
    }
    for (std::size_t offset = 0u; offset + kKeyLength <= length; ++offset) {
        if (!bytes_match(data, length, offset, kSchemaKey, kKeyLength)) {
            continue;
        }
        std::size_t cursor = offset + kKeyLength;
        while (cursor < length && json_space(data[cursor])) ++cursor;
        if (cursor >= length || data[cursor] !=
                static_cast<std::uint8_t>(':')) {
            continue;
        }
        ++cursor;
        while (cursor < length && json_space(data[cursor])) ++cursor;
        if (bytes_match(
                data, length, cursor, kSchemaValue, kValueLength)) {
            return true;
        }
    }
    return false;
}

bool valid_hash(const char* value) noexcept {
    if (value == nullptr) return false;
    for (std::size_t i = 0u; i < 64u; ++i) {
        const char c = value[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) {
            return false;
        }
    }
    return value[64] == '\0';
}

class JsonCursor final {
public:
    JsonCursor(
        const std::uint8_t* data,
        std::size_t length,
        FlightPackageSemanticReport* report) noexcept
        : data_(data), length_(length), report_(report) {}

    std::size_t offset() const noexcept { return position_; }
    bool finished() const noexcept { return position_ == length_; }

    bool take(char token, const char* field) noexcept {
        if (position_ >= length_ || data_[position_] !=
                static_cast<std::uint8_t>(token)) {
            error(field, "unexpected JSON token");
            return false;
        }
        ++position_;
        return true;
    }

    bool peek(char token) const noexcept {
        return position_ < length_ &&
            data_[position_] == static_cast<std::uint8_t>(token);
    }

    bool parse_string(
        char* output,
        std::size_t capacity,
        const char* field) noexcept {
        if (output == nullptr || capacity == 0u || !take('"', field)) {
            return false;
        }
        std::size_t written = 0u;
        while (position_ < length_) {
            const std::uint8_t byte = data_[position_++];
            if (byte == static_cast<std::uint8_t>('"')) {
                if (written >= capacity) {
                    error(field, "JSON string exceeds fixed capacity",
                          FlightPackageSemanticStatus::BoundsExceeded);
                    return false;
                }
                output[written] = '\0';
                return true;
            }
            if (byte < 0x20u) {
                error(field, "JSON string contains a control byte");
                return false;
            }
            std::uint8_t decoded = byte;
            if (byte == static_cast<std::uint8_t>('\\')) {
                if (position_ >= length_) {
                    error(field, "truncated JSON escape");
                    return false;
                }
                const std::uint8_t escaped = data_[position_++];
                switch (escaped) {
                    case '"': decoded = '"'; break;
                    case '\\': decoded = '\\'; break;
                    case '/': decoded = '/'; break;
                    case 'b': decoded = '\b'; break;
                    case 'f': decoded = '\f'; break;
                    case 'n': decoded = '\n'; break;
                    case 'r': decoded = '\r'; break;
                    case 't': decoded = '\t'; break;
                    default:
                        error(field, "unsupported JSON escape");
                        return false;
                }
            }
            if (written + 1u >= capacity) {
                error(field, "JSON string exceeds fixed capacity",
                      FlightPackageSemanticStatus::BoundsExceeded);
                return false;
            }
            output[written++] = static_cast<char>(decoded);
        }
        error(field, "unterminated JSON string");
        return false;
    }

    bool parse_bool(bool* output, const char* field) noexcept {
        if (match_literal("true")) {
            *output = true;
            return true;
        }
        if (match_literal("false")) {
            *output = false;
            return true;
        }
        error(field, "expected JSON boolean");
        return false;
    }

    bool parse_number(double* output, const char* field) noexcept {
        if (output == nullptr || position_ >= length_) {
            error(field, "expected JSON number");
            return false;
        }
        bool negative = false;
        if (peek('-')) {
            negative = true;
            ++position_;
        }
        if (position_ >= length_ || data_[position_] < '0' ||
            data_[position_] > '9') {
            error(field, "JSON number has no integer digits");
            return false;
        }
        double value = 0.0;
        if (data_[position_] == '0') {
            ++position_;
            if (position_ < length_ && data_[position_] >= '0' &&
                data_[position_] <= '9') {
                error(field, "JSON number has a leading zero");
                return false;
            }
        } else {
            while (position_ < length_ && data_[position_] >= '0' &&
                   data_[position_] <= '9') {
                value = value * 10.0 +
                    static_cast<double>(data_[position_] - '0');
                ++position_;
            }
        }
        if (peek('.')) {
            ++position_;
            if (position_ >= length_ || data_[position_] < '0' ||
                data_[position_] > '9') {
                error(field, "JSON fraction has no digits");
                return false;
            }
            double scale = 0.1;
            while (position_ < length_ && data_[position_] >= '0' &&
                   data_[position_] <= '9') {
                value += static_cast<double>(data_[position_] - '0') * scale;
                scale *= 0.1;
                ++position_;
            }
        }
        if (peek('e') || peek('E')) {
            ++position_;
            bool exponent_negative = false;
            if (peek('-') || peek('+')) {
                exponent_negative = peek('-');
                ++position_;
            }
            if (position_ >= length_ || data_[position_] < '0' ||
                data_[position_] > '9') {
                error(field, "JSON exponent has no digits");
                return false;
            }
            int exponent = 0;
            while (position_ < length_ && data_[position_] >= '0' &&
                   data_[position_] <= '9') {
                exponent = exponent * 10 +
                    static_cast<int>(data_[position_] - '0');
                if (exponent > 308) {
                    error(field, "JSON exponent exceeds bounded range");
                    return false;
                }
                ++position_;
            }
            double multiplier = 1.0;
            for (int i = 0; i < exponent; ++i) multiplier *= 10.0;
            value = exponent_negative ? value / multiplier : value * multiplier;
        }
        value = negative ? -value : value;
        if (!std::isfinite(value)) {
            error(field, "JSON number is non-finite");
            return false;
        }
        *output = value;
        return true;
    }

    bool parse_u32(std::uint32_t* output, const char* field) noexcept {
        double value = 0.0;
        if (!parse_number(&value, field) || value < 0.0 ||
            value > 4294967295.0) {
            if (report_ != nullptr && report_->status ==
                    FlightPackageSemanticStatus::Ok) {
                error(field, "integer is outside uint32 range");
            }
            return false;
        }
        const auto converted = static_cast<std::uint32_t>(value);
        if (static_cast<double>(converted) != value) {
            error(field, "expected an integer");
            return false;
        }
        *output = converted;
        return true;
    }

    void error(
        const char* field,
        const char* reason,
        FlightPackageSemanticStatus status =
            FlightPackageSemanticStatus::InvalidJson) noexcept {
        set_report(report_, status, field, reason, position_);
    }

private:
    bool match_literal(const char* literal) noexcept {
        std::size_t size = 0u;
        while (literal[size] != '\0') ++size;
        if (size > length_ - position_) return false;
        for (std::size_t i = 0u; i < size; ++i) {
            if (data_[position_ + i] !=
                static_cast<std::uint8_t>(literal[i])) return false;
        }
        position_ += size;
        return true;
    }

    const std::uint8_t* data_ = nullptr;
    std::size_t length_ = 0u;
    std::size_t position_ = 0u;
    FlightPackageSemanticReport* report_ = nullptr;
};

bool mark_field(
    std::uint64_t* seen,
    std::uint64_t bit,
    JsonCursor& cursor,
    const char* field) noexcept {
    if ((*seen & bit) != 0u) {
        cursor.error(field, "duplicate JSON field",
                     FlightPackageSemanticStatus::DuplicateField);
        return false;
    }
    *seen |= bit;
    return true;
}

bool finish_fields(
    std::uint64_t seen,
    std::uint64_t required,
    JsonCursor& cursor,
    const char* field) noexcept {
    if ((seen & required) != required) {
        cursor.error(field, "required JSON field is missing",
                     FlightPackageSemanticStatus::MissingField);
        return false;
    }
    return true;
}

bool parse_nullable_number(
    JsonCursor& cursor,
    bool* present,
    double* value,
    const char* field) noexcept {
    if (cursor.peek('n')) {
        // The generic reader intentionally has no untyped skip path. Parse
        // canonical null byte-for-byte through four token reads.
        if (!cursor.take('n', field) || !cursor.take('u', field) ||
            !cursor.take('l', field) || !cursor.take('l', field)) return false;
        *present = false;
        *value = 0.0;
        return true;
    }
    *present = true;
    return cursor.parse_number(value, field);
}

bool parse_scheduler_rates(
    JsonCursor& cursor,
    FlightSchedulerRates* output,
    const char* field) noexcept {
    if (!cursor.take('{', field)) return false;
    std::uint64_t seen = 0u;
    bool first = true;
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', field)) return false;
        char key[32] = {};
        if (!cursor.parse_string(key, sizeof(key), field) ||
            !cursor.take(':', key)) return false;
        double* destination = nullptr;
        std::uint64_t bit = 0u;
        if (text_equal(key, "allocation_hz")) {
            destination = &output->allocation_hz; bit = 1u << 0u;
        } else if (text_equal(key, "control_hz")) {
            destination = &output->control_hz; bit = 1u << 1u;
        } else if (text_equal(key, "guidance_hz")) {
            destination = &output->guidance_hz; bit = 1u << 2u;
        } else if (text_equal(key, "health_hz")) {
            destination = &output->health_hz; bit = 1u << 3u;
        } else if (text_equal(key, "nav_hz")) {
            destination = &output->nav_hz; bit = 1u << 4u;
        } else if (text_equal(key, "telemetry_hz")) {
            destination = &output->telemetry_hz; bit = 1u << 5u;
        } else {
            cursor.error(key, "unknown scheduler-rate field",
                         FlightPackageSemanticStatus::UnknownField);
            return false;
        }
        if (!mark_field(&seen, bit, cursor, key) ||
            !cursor.parse_number(destination, key)) return false;
        first = false;
    }
    if (!cursor.take('}', field) || !finish_fields(seen, 0x3Fu, cursor, field)) {
        return false;
    }
    if (output->nav_hz <= 0.0 || output->nav_hz > 5000.0 ||
        output->guidance_hz <= 0.0 || output->guidance_hz > 5000.0 ||
        output->control_hz <= 0.0 || output->control_hz > 5000.0 ||
        output->allocation_hz <= 0.0 || output->allocation_hz > 5000.0 ||
        output->telemetry_hz <= 0.0 || output->telemetry_hz > 1000.0 ||
        output->health_hz <= 0.0 || output->health_hz > 1000.0) {
        cursor.error(field, "scheduler rates are outside bounded ranges",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_allowed_launch_modes(
    JsonCursor& cursor,
    FlightQualifiedEnvelope* output,
    const char* field) noexcept {
    if (!cursor.take('[', field)) return false;
    bool first = true;
    std::size_t count = 0u;
    while (!cursor.peek(']')) {
        if (!first && !cursor.take(',', field)) return false;
        char value[16] = {};
        if (!cursor.parse_string(value, sizeof(value), field)) return false;
        if (text_equal(value, "ground") && !output->allow_ground_launch) {
            output->allow_ground_launch = true;
        } else if (text_equal(value, "air") && !output->allow_air_launch) {
            output->allow_air_launch = true;
        } else if (text_equal(value, "sea") && !output->allow_sea_launch) {
            output->allow_sea_launch = true;
        } else {
            cursor.error(field, "unknown or duplicate launch mode",
                         FlightPackageSemanticStatus::InvalidValue);
            return false;
        }
        ++count;
        first = false;
    }
    if (!cursor.take(']', field)) return false;
    if (count == 0u) {
        cursor.error(field, "launch-mode set is empty",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_qualified_envelope(
    JsonCursor& cursor,
    FlightQualifiedEnvelope* output,
    const char* field) noexcept {
    if (!cursor.take('{', field)) return false;
    std::uint64_t seen = 0u;
    bool first = true;
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', field)) return false;
        char key[40] = {};
        if (!cursor.parse_string(key, sizeof(key), field) ||
            !cursor.take(':', key)) return false;
        double* destination = nullptr;
        std::uint64_t bit = 0u;
        if (text_equal(key, "allowed_launch_modes")) {
            bit = 1u << 0u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !parse_allowed_launch_modes(cursor, output, key)) return false;
            first = false;
            continue;
        } else if (text_equal(key, "altitude_m_max")) {
            destination = &output->altitude_m_max; bit = 1u << 1u;
        } else if (text_equal(key, "altitude_m_min")) {
            destination = &output->altitude_m_min; bit = 1u << 2u;
        } else if (text_equal(key, "mach_max")) {
            destination = &output->mach_max; bit = 1u << 3u;
        } else if (text_equal(key, "mach_min")) {
            destination = &output->mach_min; bit = 1u << 4u;
        } else if (text_equal(key, "mass_kg_max")) {
            destination = &output->mass_kg_max; bit = 1u << 5u;
        } else if (text_equal(key, "mass_kg_min")) {
            destination = &output->mass_kg_min; bit = 1u << 6u;
        } else if (text_equal(key, "max_target_range_m")) {
            destination = &output->max_target_range_m; bit = 1u << 7u;
        } else if (text_equal(key, "max_waypoints")) {
            bit = 1u << 8u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !cursor.parse_u32(&output->max_waypoints, key)) return false;
            first = false;
            continue;
        } else if (text_equal(key, "qbar_pa_max")) {
            destination = &output->qbar_pa_max; bit = 1u << 9u;
        } else if (text_equal(key, "qbar_pa_min")) {
            destination = &output->qbar_pa_min; bit = 1u << 10u;
        } else if (text_equal(key, "speed_m_s_max")) {
            destination = &output->speed_m_s_max; bit = 1u << 11u;
        } else if (text_equal(key, "speed_m_s_min")) {
            destination = &output->speed_m_s_min; bit = 1u << 12u;
        } else {
            cursor.error(key, "unknown qualified-envelope field",
                         FlightPackageSemanticStatus::UnknownField);
            return false;
        }
        if (!mark_field(&seen, bit, cursor, key) ||
            !cursor.parse_number(destination, key)) return false;
        first = false;
    }
    constexpr std::uint64_t kRequired = (1u << 13u) - 1u;
    if (!cursor.take('}', field) ||
        !finish_fields(seen, kRequired, cursor, field)) return false;
    if (output->altitude_m_min < -1000.0 ||
        output->altitude_m_max > 2000000.0 ||
        output->altitude_m_min > output->altitude_m_max ||
        output->speed_m_s_min < 0.0 || output->speed_m_s_max > 20000.0 ||
        output->speed_m_s_min > output->speed_m_s_max ||
        output->mach_min < 0.0 || output->mach_max > 100.0 ||
        output->mach_min > output->mach_max ||
        output->qbar_pa_min < 0.0 || output->qbar_pa_max > 100000000.0 ||
        output->qbar_pa_min > output->qbar_pa_max ||
        output->mass_kg_min <= 0.0 ||
        output->mass_kg_max > 10000000.0 ||
        output->mass_kg_min > output->mass_kg_max ||
        output->max_target_range_m <= 0.0 ||
        output->max_target_range_m > 20000000.0 ||
        output->max_waypoints > 32u) {
        cursor.error(field, "qualified envelope is not physically ordered",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_guidance_segment(
    JsonCursor& cursor,
    FlightGuidanceSegment* output,
    const char* field) noexcept {
    if (!cursor.take('{', field)) return false;
    std::uint64_t seen = 0u;
    bool first = true;
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', field)) return false;
        char key[40] = {};
        if (!cursor.parse_string(key, sizeof(key), field) ||
            !cursor.take(':', key)) return false;
        if (text_equal(key, "guard")) {
            if (!mark_field(&seen, 1u << 0u, cursor, key) ||
                !cursor.parse_string(output->guard_id,
                    sizeof(output->guard_id), key)) return false;
        } else if (text_equal(key, "guard_dwell_s")) {
            if (!mark_field(&seen, 1u << 1u, cursor, key) ||
                !cursor.parse_number(&output->guard_dwell_s, key)) return false;
        } else if (text_equal(key, "guard_value")) {
            if (!mark_field(&seen, 1u << 2u, cursor, key) ||
                !parse_nullable_number(cursor, &output->has_guard_value,
                    &output->guard_value, key)) return false;
        } else if (text_equal(key, "handoff_duration_s")) {
            if (!mark_field(&seen, 1u << 3u, cursor, key) ||
                !cursor.parse_number(&output->handoff_duration_s, key)) return false;
        } else if (text_equal(key, "handoff_slew_rate_mps3")) {
            if (!mark_field(&seen, 1u << 4u, cursor, key) ||
                !cursor.parse_number(&output->handoff_slew_rate_mps3, key)) return false;
        } else if (text_equal(key, "handoff_type")) {
            char handoff[16] = {};
            if (!mark_field(&seen, 1u << 5u, cursor, key) ||
                !cursor.parse_string(handoff, sizeof(handoff), key)) return false;
            if (text_equal(handoff, "crossfade")) output->crossfade_handoff = true;
            else if (!text_equal(handoff, "immediate")) {
                cursor.error(key, "unknown handoff type",
                             FlightPackageSemanticStatus::InvalidValue);
                return false;
            }
        } else if (text_equal(key, "law_id")) {
            if (!mark_field(&seen, 1u << 6u, cursor, key) ||
                !cursor.parse_string(output->law_id,
                    sizeof(output->law_id), key)) return false;
        } else if (text_equal(key, "preactivation_policy")) {
            if (!mark_field(&seen, 1u << 7u, cursor, key) ||
                !cursor.parse_string(output->preactivation_policy,
                    sizeof(output->preactivation_policy), key)) return false;
        } else if (text_equal(key, "reference_epoch")) {
            if (!mark_field(&seen, 1u << 8u, cursor, key) ||
                !cursor.parse_string(output->reference_epoch,
                    sizeof(output->reference_epoch), key)) return false;
        } else if (text_equal(key, "reset_policy")) {
            if (!mark_field(&seen, 1u << 9u, cursor, key) ||
                !cursor.parse_string(output->reset_policy,
                    sizeof(output->reset_policy), key)) return false;
        } else {
            cursor.error(key, "unknown guidance-segment field",
                         FlightPackageSemanticStatus::UnknownField);
            return false;
        }
        first = false;
    }
    if (!cursor.take('}', field) ||
        !finish_fields(seen, 0x3FFu, cursor, field)) return false;
    if (output->law_id[0] == '\0' || output->guard_id[0] == '\0' ||
        output->reference_epoch[0] == '\0' ||
        output->preactivation_policy[0] == '\0' ||
        output->reset_policy[0] == '\0' ||
        output->guard_dwell_s < 0.0 || output->guard_dwell_s > 60.0 ||
        output->handoff_duration_s < 0.0 ||
        output->handoff_duration_s > 30.0 ||
        output->handoff_slew_rate_mps3 < 0.0 ||
        output->handoff_slew_rate_mps3 > 10000.0) {
        cursor.error(field, "guidance segment is outside its contract",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_guidance_program(
    JsonCursor& cursor,
    FlightGncRuntimePackage* output,
    const char* field) noexcept {
    if (!cursor.take('[', field)) return false;
    bool first = true;
    while (!cursor.peek(']')) {
        if (!first && !cursor.take(',', field)) return false;
        if (output->guidance_segment_count >=
                kMaxFlightGncGuidanceSegments) {
            cursor.error(field, "guidance program exceeds fixed capacity",
                         FlightPackageSemanticStatus::BoundsExceeded);
            return false;
        }
        if (!parse_guidance_segment(cursor,
                &output->guidance_program[output->guidance_segment_count],
                field)) return false;
        ++output->guidance_segment_count;
        first = false;
    }
    return cursor.take(']', field);
}

bool parse_runtime_parameter(
    JsonCursor& cursor,
    FlightRuntimeParameter* output,
    const char* field) noexcept {
    if (!cursor.take('{', field)) return false;
    std::uint64_t seen = 0u;
    bool first = true;
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', field)) return false;
        char key[24] = {};
        if (!cursor.parse_string(key, sizeof(key), field) ||
            !cursor.take(':', key)) return false;
        if (text_equal(key, "path")) {
            if (!mark_field(&seen, 1u, cursor, key) ||
                !cursor.parse_string(output->path, sizeof(output->path), key)) return false;
        } else if (text_equal(key, "source")) {
            char source[24] = {};
            if (!mark_field(&seen, 2u, cursor, key) ||
                !cursor.parse_string(source, sizeof(source), key)) return false;
            if (!text_equal(source, "gnc_design")) {
                cursor.error(key, "runtime parameter has wrong source",
                             FlightPackageSemanticStatus::InvalidValue);
                return false;
            }
        } else if (text_equal(key, "unit")) {
            if (!mark_field(&seen, 4u, cursor, key) ||
                !cursor.parse_string(output->unit, sizeof(output->unit), key)) return false;
        } else if (text_equal(key, "value")) {
            if (!mark_field(&seen, 8u, cursor, key) ||
                !cursor.parse_number(&output->value, key)) return false;
        } else {
            cursor.error(key, "unknown runtime-parameter field",
                         FlightPackageSemanticStatus::UnknownField);
            return false;
        }
        first = false;
    }
    if (!cursor.take('}', field) ||
        !finish_fields(seen, 0xFu, cursor, field)) return false;
    if (output->path[0] == '\0' || output->unit[0] == '\0' ||
        !(std::strncmp(output->path, "navigation.", 11u) == 0 ||
          std::strncmp(output->path, "guidance.", 9u) == 0 ||
          std::strncmp(output->path, "control.", 8u) == 0 ||
          std::strncmp(output->path, "allocation.", 11u) == 0 ||
          std::strncmp(output->path, "actuators.", 10u) == 0)) {
        cursor.error(field, "runtime parameter path or unit is invalid",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_runtime_parameters(
    JsonCursor& cursor,
    FlightGncRuntimePackage* output,
    const char* field) noexcept {
    if (!cursor.take('[', field)) return false;
    bool first = true;
    while (!cursor.peek(']')) {
        if (!first && !cursor.take(',', field)) return false;
        if (output->runtime_parameter_count >= kMaxRuntimeParameters) {
            cursor.error(field, "runtime parameters exceed fixed capacity",
                         FlightPackageSemanticStatus::BoundsExceeded);
            return false;
        }
        if (!parse_runtime_parameter(cursor,
                &output->runtime_parameters[output->runtime_parameter_count],
                field)) return false;
        ++output->runtime_parameter_count;
        first = false;
    }
    return cursor.take(']', field);
}

bool parse_sensor_phase(
    JsonCursor& cursor,
    FlightSensorPhase* output,
    const char* field) noexcept {
    char value[16] = {};
    if (!cursor.parse_string(value, sizeof(value), field)) return false;
    if (text_equal(value, "boost")) *output = FlightSensorPhase::Boost;
    else if (text_equal(value, "coast")) *output = FlightSensorPhase::Coast;
    else if (text_equal(value, "terminal")) *output = FlightSensorPhase::Terminal;
    else {
        cursor.error(field, "unknown sensor phase",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_sensor_kind(
    JsonCursor& cursor,
    FlightSensorKind* output,
    const char* field) noexcept {
    char value[16] = {};
    if (!cursor.parse_string(value, sizeof(value), field)) return false;
    if (text_equal(value, "imu")) *output = FlightSensorKind::Imu;
    else if (text_equal(value, "baro")) *output = FlightSensorKind::Baro;
    else if (text_equal(value, "mag")) *output = FlightSensorKind::Mag;
    else if (text_equal(value, "gps")) *output = FlightSensorKind::Gps;
    else {
        cursor.error(field, "unknown sensor kind",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_sensor_row(
    JsonCursor& cursor,
    FlightSensorAcceptance* output,
    const char* field) noexcept {
    if (!cursor.take('{', field)) return false;
    std::uint64_t seen = 0u;
    bool first = true;
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', field)) return false;
        char key[16] = {};
        if (!cursor.parse_string(key, sizeof(key), field) ||
            !cursor.take(':', key)) return false;
        if (text_equal(key, "accepted")) {
            if (!mark_field(&seen, 1u, cursor, key) ||
                !cursor.parse_bool(&output->accepted, key)) return false;
        } else if (text_equal(key, "phase")) {
            if (!mark_field(&seen, 2u, cursor, key) ||
                !parse_sensor_phase(cursor, &output->phase, key)) return false;
        } else if (text_equal(key, "sensor")) {
            if (!mark_field(&seen, 4u, cursor, key) ||
                !parse_sensor_kind(cursor, &output->sensor, key)) return false;
        } else {
            cursor.error(key, "unknown sensor-acceptance field",
                         FlightPackageSemanticStatus::UnknownField);
            return false;
        }
        first = false;
    }
    return cursor.take('}', field) && finish_fields(seen, 7u, cursor, field);
}

bool parse_sensor_matrix(
    JsonCursor& cursor,
    FlightGncRuntimePackage* output,
    const char* field) noexcept {
    if (!cursor.take('[', field)) return false;
    bool first = true;
    while (!cursor.peek(']')) {
        if (!first && !cursor.take(',', field)) return false;
        if (output->sensor_acceptance_count >= kMaxSensorAcceptanceRows) {
            cursor.error(field, "sensor matrix exceeds fixed capacity",
                         FlightPackageSemanticStatus::BoundsExceeded);
            return false;
        }
        if (!parse_sensor_row(cursor,
                &output->sensor_acceptance[output->sensor_acceptance_count],
                field)) return false;
        ++output->sensor_acceptance_count;
        first = false;
    }
    return cursor.take(']', field);
}

bool parse_derived_model(
    JsonCursor& cursor,
    FlightDerivedRuntimeModel* output,
    const char* field) noexcept {
    if (!cursor.take('{', field)) return false;
    std::uint64_t seen = 0u;
    bool first = true;
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', field)) return false;
        char key[24] = {};
        if (!cursor.parse_string(key, sizeof(key), field) ||
            !cursor.take(':', key)) return false;
        if (text_equal(key, "derivation_id")) {
            if (!mark_field(&seen, 1u, cursor, key) ||
                !cursor.parse_string(output->derivation_id,
                    sizeof(output->derivation_id), key)) return false;
        } else if (text_equal(key, "field_id")) {
            if (!mark_field(&seen, 2u, cursor, key) ||
                !cursor.parse_string(output->field_id,
                    sizeof(output->field_id), key)) return false;
        } else if (text_equal(key, "frame")) {
            if (!mark_field(&seen, 4u, cursor, key) ||
                !cursor.parse_string(output->frame, sizeof(output->frame), key)) return false;
        } else if (text_equal(key, "source_hash")) {
            if (!mark_field(&seen, 8u, cursor, key) ||
                !cursor.parse_string(output->source_hash,
                    sizeof(output->source_hash), key)) return false;
        } else if (text_equal(key, "unit")) {
            if (!mark_field(&seen, 16u, cursor, key) ||
                !cursor.parse_string(output->unit, sizeof(output->unit), key)) return false;
        } else if (text_equal(key, "value")) {
            if (!mark_field(&seen, 32u, cursor, key) ||
                !cursor.parse_number(&output->value, key)) return false;
        } else {
            cursor.error(key, "unknown derived-model field",
                         FlightPackageSemanticStatus::UnknownField);
            return false;
        }
        first = false;
    }
    if (!cursor.take('}', field) || !finish_fields(seen, 0x3Fu, cursor, field)) {
        return false;
    }
    if (output->field_id[0] == '\0' || output->unit[0] == '\0' ||
        output->frame[0] == '\0' || output->derivation_id[0] == '\0' ||
        !valid_hash(output->source_hash)) {
        cursor.error(field, "derived model has invalid source hash",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_derived_models(
    JsonCursor& cursor,
    FlightGncRuntimePackage* output,
    const char* field) noexcept {
    if (!cursor.take('[', field)) return false;
    bool first = true;
    while (!cursor.peek(']')) {
        if (!first && !cursor.take(',', field)) return false;
        if (output->derived_model_count >= kMaxDerivedRuntimeModels) {
            cursor.error(field, "derived models exceed fixed capacity",
                         FlightPackageSemanticStatus::BoundsExceeded);
            return false;
        }
        if (!parse_derived_model(cursor,
                &output->derived_models[output->derived_model_count], field)) return false;
        ++output->derived_model_count;
        first = false;
    }
    return cursor.take(']', field);
}

bool parse_gain_schedule_artifact(
    JsonCursor& cursor,
    FlightGainScheduleArtifact* output,
    const char* field) noexcept {
    if (output == nullptr || !cursor.take('{', field)) return false;
    output->present = true;
    std::uint64_t seen = 0u;
    bool first = true;
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', field)) return false;
        char key[24] = {};
        if (!cursor.parse_string(key, sizeof(key), field) ||
            !cursor.take(':', key)) return false;
        if (text_equal(key, "format")) {
            char format[8] = {};
            if (!mark_field(&seen, 1u << 0u, cursor, key) ||
                !cursor.parse_string(format, sizeof(format), key)) return false;
            if (text_equal(format, "jgtb")) {
                output->format = FlightGainScheduleFormat::Jgtb;
            } else if (text_equal(format, "jtls")) {
                output->format = FlightGainScheduleFormat::Jtls;
            } else if (text_equal(format, "jtlq")) {
                output->format = FlightGainScheduleFormat::Jtlq;
            } else {
                cursor.error(key, "unknown gain-schedule format",
                             FlightPackageSemanticStatus::InvalidValue);
                return false;
            }
        } else if (text_equal(key, "sha256")) {
            if (!mark_field(&seen, 1u << 1u, cursor, key) ||
                !cursor.parse_string(output->sha256,
                    sizeof(output->sha256), key)) return false;
        } else if (text_equal(key, "byte_length")) {
            if (!mark_field(&seen, 1u << 2u, cursor, key) ||
                !cursor.parse_u32(&output->byte_length, key)) return false;
        } else if (text_equal(key, "design_dt_s")) {
            if (!mark_field(&seen, 1u << 3u, cursor, key) ||
                !cursor.parse_number(&output->design_dt_s, key)) return false;
        } else {
            cursor.error(key, "unknown gain-schedule artifact field",
                         FlightPackageSemanticStatus::UnknownField);
            return false;
        }
        first = false;
    }
    if (!cursor.take('}', field) ||
        !finish_fields(seen, 0x0Fu, cursor, field)) return false;
    if (!valid_hash(output->sha256) || output->byte_length == 0u ||
        !std::isfinite(output->design_dt_s) || output->design_dt_s <= 0.0) {
        cursor.error(field, "gain-schedule artifact binding is invalid",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_seeker(
    JsonCursor& cursor,
    FlightSeekerRuntimeConfig* output,
    const char* field) noexcept {
    if (!cursor.take('{', field)) return false;
    output->present = true;
    std::uint64_t seen = 0u;
    bool first = true;
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', field)) return false;
        char key[40] = {};
        if (!cursor.parse_string(key, sizeof(key), field) ||
            !cursor.take(':', key)) return false;
        if (text_equal(key, "activation_guard")) {
            if (!mark_field(&seen, 1u << 0u, cursor, key) ||
                !cursor.parse_string(output->activation_guard,
                    sizeof(output->activation_guard), key)) return false;
        } else if (text_equal(key, "activation_guard_value")) {
            if (!mark_field(&seen, 1u << 1u, cursor, key) ||
                !parse_nullable_number(cursor, &output->has_activation_guard_value,
                    &output->activation_guard_value, key)) return false;
        } else if (text_equal(key, "boresight_az_rad")) {
            if (!mark_field(&seen, 1u << 2u, cursor, key) ||
                !cursor.parse_number(&output->boresight_az_rad, key)) return false;
        } else if (text_equal(key, "boresight_el_rad")) {
            if (!mark_field(&seen, 1u << 3u, cursor, key) ||
                !cursor.parse_number(&output->boresight_el_rad, key)) return false;
        } else if (text_equal(key, "fov_half_angle_rad")) {
            if (!mark_field(&seen, 1u << 4u, cursor, key) ||
                !cursor.parse_number(&output->fov_half_angle_rad, key)) return false;
        } else if (text_equal(key, "kind")) {
            if (!mark_field(&seen, 1u << 5u, cursor, key) ||
                !cursor.parse_string(output->kind, sizeof(output->kind), key)) return false;
        } else if (text_equal(key, "max_range_m")) {
            if (!mark_field(&seen, 1u << 6u, cursor, key) ||
                !cursor.parse_number(&output->max_range_m, key)) return false;
        } else if (text_equal(key, "min_range_m")) {
            if (!mark_field(&seen, 1u << 7u, cursor, key) ||
                !cursor.parse_number(&output->min_range_m, key)) return false;
        } else {
            cursor.error(key, "unknown seeker field",
                         FlightPackageSemanticStatus::UnknownField);
            return false;
        }
        first = false;
    }
    if (!cursor.take('}', field) ||
        !finish_fields(seen, 0xFFu, cursor, field)) return false;
    if (!(text_equal(output->kind, "IR") ||
          text_equal(output->kind, "RFActive") ||
          text_equal(output->kind, "RFSemiActive") ||
          text_equal(output->kind, "Optical") ||
          text_equal(output->kind, "Multispectral")) ||
        output->activation_guard[0] == '\0' ||
        output->fov_half_angle_rad <= 0.0 ||
        output->fov_half_angle_rad > 3.14159265358979323846 ||
        output->boresight_az_rad < -3.14159265358979323846 ||
        output->boresight_az_rad > 3.14159265358979323846 ||
        output->boresight_el_rad < -1.57079632679489661923 ||
        output->boresight_el_rad > 1.57079632679489661923 ||
        output->min_range_m < 0.0 || output->min_range_m > 100000.0 ||
        output->max_range_m <= 0.0 || output->max_range_m > 1000000.0 ||
        output->min_range_m > output->max_range_m) {
        cursor.error(field, "seeker configuration is outside its contract",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_board_event_type(
    JsonCursor& cursor,
    BoardEventType* output,
    const char* field) noexcept {
    char value[24] = {};
    if (!cursor.parse_string(value, sizeof(value), field)) return false;
    if (text_equal(value, "separate_stage")) {
        *output = BoardEventType::SeparateStage;
    } else if (text_equal(value, "ignite_stage")) {
        *output = BoardEventType::IgniteStage;
    } else if (text_equal(value, "fire_pyro")) {
        *output = BoardEventType::FirePyro;
    } else if (text_equal(value, "deploy_device")) {
        *output = BoardEventType::DeployDevice;
    } else {
        cursor.error(field, "unknown board event type",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_board_endpoint_role(
    JsonCursor& cursor,
    BoardEventEndpointRole* output,
    const char* field) noexcept {
    char value[32] = {};
    if (!cursor.parse_string(value, sizeof(value), field)) return false;
    if (text_equal(value, "pyro")) {
        *output = BoardEventEndpointRole::Pyro;
    } else if (text_equal(value, "propulsion-interface")) {
        *output = BoardEventEndpointRole::PropulsionInterface;
    } else if (text_equal(value, "motor")) {
        *output = BoardEventEndpointRole::Motor;
    } else {
        cursor.error(field, "unknown board endpoint role",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_board_continuity(
    JsonCursor& cursor,
    BoardEventContinuityPolicy* output,
    const char* field) noexcept {
    char value[16] = {};
    if (!cursor.parse_string(value, sizeof(value), field)) return false;
    if (text_equal(value, "required")) {
        *output = BoardEventContinuityPolicy::Required;
    } else if (text_equal(value, "not_required")) {
        *output = BoardEventContinuityPolicy::NotRequired;
    } else {
        cursor.error(field, "unknown continuity policy",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_board_acknowledgement(
    JsonCursor& cursor,
    BoardEventAcknowledgementPolicy* output,
    const char* field) noexcept {
    char value[16] = {};
    if (!cursor.parse_string(value, sizeof(value), field)) return false;
    if (text_equal(value, "required")) {
        *output = BoardEventAcknowledgementPolicy::Required;
    } else if (text_equal(value, "not_expected")) {
        *output = BoardEventAcknowledgementPolicy::NotExpected;
    } else {
        cursor.error(field, "unknown acknowledgement policy",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_board_refusal(
    JsonCursor& cursor,
    BoardEventRefusalPolicy* output,
    const char* field) noexcept {
    char value[24] = {};
    if (!cursor.parse_string(value, sizeof(value), field)) return false;
    if (text_equal(value, "fail_closed")) {
        *output = BoardEventRefusalPolicy::FailClosed;
    } else if (text_equal(value, "hold_and_report")) {
        *output = BoardEventRefusalPolicy::HoldAndReport;
    } else {
        cursor.error(field, "unknown refusal policy",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool parse_board_phase(
    JsonCursor& cursor,
    dynamics::FlightPhase* output,
    const char* field) noexcept {
    char value[16] = {};
    if (!cursor.parse_string(value, sizeof(value), field)) return false;
    if (text_equal(value, "standby")) {
        *output = dynamics::FlightPhase::SafeOnPad;
    } else if (text_equal(value, "armed")) {
        *output = dynamics::FlightPhase::Armed;
    } else if (text_equal(value, "boost")) {
        *output = dynamics::FlightPhase::PoweredAscent;
    } else if (text_equal(value, "coast") || text_equal(value, "free_flight")) {
        *output = dynamics::FlightPhase::CoastAscent;
    } else if (text_equal(value, "terminal")) {
        *output = dynamics::FlightPhase::Terminal;
    } else {
        cursor.error(field, "unknown event phase predicate",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    return true;
}

bool map_gnc_fact(
    const char* value,
    std::uint8_t* output) noexcept {
    if (text_equal(value, "guidance_ready")) {
        *output = static_cast<std::uint8_t>(BoardEventGncFact::GuidanceReady);
    } else if (text_equal(value, "target_track_valid")) {
        *output = static_cast<std::uint8_t>(
            BoardEventGncFact::TargetTrackValid);
    } else if (text_equal(value, "seeker_lock_valid")) {
        *output = static_cast<std::uint8_t>(
            BoardEventGncFact::SeekerLockValid);
    } else if (text_equal(value, "navigation_solution_valid")) {
        *output = static_cast<std::uint8_t>(
            BoardEventGncFact::NavigationSolutionValid);
    } else {
        return false;
    }
    return true;
}

bool map_sensor_fact(
    const char* value,
    std::uint8_t* output) noexcept {
    if (text_equal(value, "continuity_ok")) {
        *output = static_cast<std::uint8_t>(BoardEventSensorFact::ContinuityOk);
    } else if (text_equal(value, "separation_confirmed")) {
        *output = static_cast<std::uint8_t>(
            BoardEventSensorFact::SeparationConfirmed);
    } else if (text_equal(value, "ignition_confirmed")) {
        *output = static_cast<std::uint8_t>(
            BoardEventSensorFact::IgnitionConfirmed);
    } else if (text_equal(value, "deployment_confirmed")) {
        *output = static_cast<std::uint8_t>(
            BoardEventSensorFact::DeploymentConfirmed);
    } else {
        return false;
    }
    return true;
}

bool lookup_prior_event(
    const char event_ids[kMaxBoardEventBindings][kBoardEventIdBytes],
    std::size_t prior_count,
    const char* event_id,
    std::uint8_t* output) noexcept {
    for (std::size_t i = 0u; i < prior_count; ++i) {
        if (text_equal(event_ids[i], event_id)) {
            *output = static_cast<std::uint8_t>(i);
            return true;
        }
    }
    return false;
}

bool parse_board_event_predicate(
    JsonCursor& cursor,
    BoardEventPredicate* output,
    const char event_ids[kMaxBoardEventBindings][kBoardEventIdBytes],
    std::size_t prior_count,
    const char* field) noexcept {
    if (!cursor.take('{', field)) return false;
    std::uint64_t seen = 0u;
    bool first = true;
    char kind[32] = {};
    char referenced_event[kBoardEventIdBytes] = {};
    char producer[40] = {};
    char release[40] = {};
    char fact[40] = {};
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', field)) return false;
        char key[40] = {};
        if (!cursor.parse_string(key, sizeof(key), field) ||
            !cursor.take(':', key)) return false;
        if (text_equal(key, "kind")) {
            if (!mark_field(&seen, 1ull << 0u, cursor, key) ||
                !cursor.parse_string(kind, sizeof(kind), key)) return false;
            if (text_equal(kind, "flight_phase_entered")) {
                output->kind = BoardEventPredicateKind::FlightPhaseEntered;
            } else if (text_equal(kind, "elapsed_since_event")) {
                output->kind = BoardEventPredicateKind::ElapsedSinceEvent;
            } else if (text_equal(kind, "gnc_fact")) {
                output->kind = BoardEventPredicateKind::GncFact;
            } else if (text_equal(kind, "sensor_fact")) {
                output->kind = BoardEventPredicateKind::SensorFact;
            } else if (text_equal(kind, "operator_release")) {
                output->kind = BoardEventPredicateKind::OperatorRelease;
            } else {
                cursor.error(key, "unknown event predicate kind",
                             FlightPackageSemanticStatus::InvalidValue);
                return false;
            }
        } else if (text_equal(key, "producer")) {
            if (!mark_field(&seen, 1ull << 1u, cursor, key) ||
                !cursor.parse_string(producer, sizeof(producer), key)) return false;
        } else if (text_equal(key, "phase")) {
            if (!mark_field(&seen, 1ull << 2u, cursor, key) ||
                !parse_board_phase(cursor, &output->phase, key)) return false;
        } else if (text_equal(key, "dwell_s")) {
            if (!mark_field(&seen, 1ull << 3u, cursor, key) ||
                !cursor.parse_number(&output->dwell_s, key)) return false;
        } else if (text_equal(key, "event_id")) {
            if (!mark_field(&seen, 1ull << 4u, cursor, key) ||
                !cursor.parse_string(referenced_event,
                    sizeof(referenced_event), key)) return false;
        } else if (text_equal(key, "min_elapsed_s")) {
            if (!mark_field(&seen, 1ull << 5u, cursor, key) ||
                !cursor.parse_number(&output->min_elapsed_s, key)) return false;
        } else if (text_equal(key, "fact")) {
            if (!mark_field(&seen, 1ull << 6u, cursor, key) ||
                !cursor.parse_string(fact, sizeof(fact), key)) return false;
        } else if (text_equal(key, "release")) {
            if (!mark_field(&seen, 1ull << 7u, cursor, key) ||
                !cursor.parse_string(release, sizeof(release), key)) return false;
        } else {
            cursor.error(key, "unknown board-event predicate field",
                         FlightPackageSemanticStatus::UnknownField);
            return false;
        }
        first = false;
    }
    if (!cursor.take('}', field) || !finish_fields(seen, 1ull, cursor, field)) {
        return false;
    }
    const char* expected_producer = "";
    if (output->kind == BoardEventPredicateKind::FlightPhaseEntered) {
        expected_producer = "flight_phase_manager";
        if ((seen & (1ull << 2u)) == 0u || output->dwell_s < 0.0 ||
            output->dwell_s > 60.0) {
            cursor.error(field, "invalid phase predicate",
                         FlightPackageSemanticStatus::InvalidValue);
            return false;
        }
    } else if (output->kind == BoardEventPredicateKind::ElapsedSinceEvent) {
        expected_producer = "event_coordinator";
        if ((seen & ((1ull << 4u) | (1ull << 5u))) !=
                ((1ull << 4u) | (1ull << 5u)) ||
            !lookup_prior_event(event_ids, prior_count, referenced_event,
                &output->reference_event_index) ||
            output->min_elapsed_s <= 0.0 ||
            output->min_elapsed_s > 86400.0) {
            cursor.error(field, "invalid elapsed-event predicate",
                         FlightPackageSemanticStatus::InvalidValue);
            return false;
        }
    } else if (output->kind == BoardEventPredicateKind::GncFact) {
        expected_producer = "flight_gnc_runtime";
        if ((seen & (1ull << 6u)) == 0u || output->dwell_s < 0.0 ||
            output->dwell_s > 60.0 ||
            !map_gnc_fact(fact, &output->fact_index)) {
            cursor.error(field, "invalid fact predicate",
                         FlightPackageSemanticStatus::InvalidValue);
            return false;
        }
    } else if (output->kind == BoardEventPredicateKind::SensorFact) {
        expected_producer = "board_safety_monitor";
        if ((seen & (1ull << 6u)) == 0u || output->dwell_s < 0.0 ||
            output->dwell_s > 60.0 ||
            !map_sensor_fact(fact, &output->fact_index)) {
            cursor.error(field, "invalid fact predicate",
                         FlightPackageSemanticStatus::InvalidValue);
            return false;
        }
    } else if (output->kind == BoardEventPredicateKind::OperatorRelease) {
        expected_producer = "operations_gcs";
        if (!text_equal(release, "pre_t0_event_authorized")) {
            cursor.error(field, "invalid operator-release predicate",
                         FlightPackageSemanticStatus::InvalidValue);
            return false;
        }
    }
    if ((seen & (1ull << 1u)) == 0u ||
        !text_equal(producer, expected_producer)) {
        cursor.error(field, "predicate producer does not match its authority",
                     FlightPackageSemanticStatus::AuthorityBindingMismatch);
        return false;
    }
    return true;
}

bool parse_board_event_predicates(
    JsonCursor& cursor,
    BoardEventRuntimeBinding* output,
    const char event_ids[kMaxBoardEventBindings][kBoardEventIdBytes],
    std::size_t prior_count,
    const char* field) noexcept {
    if (!cursor.take('[', field)) return false;
    bool first = true;
    while (!cursor.peek(']')) {
        if (!first && !cursor.take(',', field)) return false;
        if (output->predicate_count >= kMaxBoardEventPredicatesPerBinding) {
            cursor.error(field, "board-event predicates exceed fixed capacity",
                         FlightPackageSemanticStatus::BoundsExceeded);
            return false;
        }
        if (!parse_board_event_predicate(cursor,
                &output->predicates[output->predicate_count], event_ids,
                prior_count, field)) return false;
        ++output->predicate_count;
        first = false;
    }
    return cursor.take(']', field);
}

bool parse_board_event_dependencies(
    JsonCursor& cursor,
    BoardEventRuntimeBinding* output,
    const char event_ids[kMaxBoardEventBindings][kBoardEventIdBytes],
    std::size_t prior_count,
    const char* field) noexcept {
    if (!cursor.take('[', field)) return false;
    bool first = true;
    while (!cursor.peek(']')) {
        if (!first && !cursor.take(',', field)) return false;
        if (output->dependency_count >= kMaxBoardEventDependenciesPerBinding) {
            cursor.error(field, "board-event dependencies exceed fixed capacity",
                         FlightPackageSemanticStatus::BoundsExceeded);
            return false;
        }
        char dependency[kBoardEventIdBytes] = {};
        if (!cursor.parse_string(dependency, sizeof(dependency), field)) {
            return false;
        }
        std::uint8_t dependency_index = 0U;
        if (!lookup_prior_event(event_ids, prior_count, dependency,
                &dependency_index)) {
            cursor.error(field, "dependency does not reference a prior event",
                         FlightPackageSemanticStatus::InvalidValue);
            return false;
        }
        for (std::uint8_t i = 0U; i < output->dependency_count; ++i) {
            if (output->dependencies[i] == dependency_index) {
                cursor.error(field, "duplicate event dependency",
                             FlightPackageSemanticStatus::DuplicateField);
                return false;
            }
        }
        output->dependencies[output->dependency_count++] = dependency_index;
        first = false;
    }
    return cursor.take(']', field);
}

bool parse_board_event_binding(
    JsonCursor& cursor,
    BoardEventRuntimeBinding* output,
    char event_ids[kMaxBoardEventBindings][kBoardEventIdBytes],
    std::size_t event_index,
    const char* field) noexcept {
    if (!cursor.take('{', field)) return false;
    std::uint64_t seen = 0u;
    bool first = true;
    char scratch[kSemanticIdBytes] = {};
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', field)) return false;
        char key[40] = {};
        if (!cursor.parse_string(key, sizeof(key), field) ||
            !cursor.take(':', key)) return false;
        if (text_equal(key, "acknowledgement")) {
            if (!mark_field(&seen, 1ull << 0u, cursor, key) ||
                !parse_board_acknowledgement(
                    cursor, &output->acknowledgement, key)) return false;
        } else if (text_equal(key, "board_endpoint_id")) {
            if (!mark_field(&seen, 1ull << 1u, cursor, key) ||
                !cursor.parse_string(output->board_endpoint_id,
                    sizeof(output->board_endpoint_id), key)) return false;
        } else if (text_equal(key, "component_instance_id")) {
            if (!mark_field(&seen, 1ull << 2u, cursor, key) ||
                !cursor.parse_string(scratch, sizeof(scratch), key)) return false;
        } else if (text_equal(key, "component_role")) {
            if (!mark_field(&seen, 1ull << 3u, cursor, key) ||
                !parse_board_endpoint_role(
                    cursor, &output->endpoint_role, key)) return false;
        } else if (text_equal(key, "continuity")) {
            if (!mark_field(&seen, 1ull << 4u, cursor, key) ||
                !parse_board_continuity(cursor, &output->continuity, key)) return false;
        } else if (text_equal(key, "depends_on")) {
            if (!mark_field(&seen, 1ull << 5u, cursor, key) ||
                !parse_board_event_dependencies(
                    cursor, output, event_ids, event_index, key)) return false;
        } else if (text_equal(key, "driver_id")) {
            if (!mark_field(&seen, 1ull << 6u, cursor, key) ||
                !cursor.parse_string(output->driver_id,
                    sizeof(output->driver_id), key)) return false;
        } else if (text_equal(key, "event_id")) {
            if (!mark_field(&seen, 1ull << 7u, cursor, key) ||
                !cursor.parse_string(output->event_id,
                    sizeof(output->event_id), key)) return false;
        } else if (text_equal(key, "event_type")) {
            if (!mark_field(&seen, 1ull << 8u, cursor, key) ||
                !parse_board_event_type(cursor, &output->event_type, key)) return false;
        } else if (text_equal(key, "logical_capability_id")) {
            if (!mark_field(&seen, 1ull << 9u, cursor, key) ||
                !cursor.parse_string(scratch, sizeof(scratch), key)) return false;
        } else if (text_equal(key, "max_attempts")) {
            std::uint32_t attempts = 0U;
            if (!mark_field(&seen, 1ull << 10u, cursor, key) ||
                !cursor.parse_u32(&attempts, key)) return false;
            output->max_attempts = static_cast<std::uint8_t>(attempts);
        } else if (text_equal(key, "predicates")) {
            if (!mark_field(&seen, 1ull << 11u, cursor, key) ||
                !parse_board_event_predicates(
                    cursor, output, event_ids, event_index, key)) return false;
        } else if (text_equal(key, "refusal_policy")) {
            if (!mark_field(&seen, 1ull << 12u, cursor, key) ||
                !parse_board_refusal(cursor, &output->refusal_policy, key)) return false;
        } else if (text_equal(key, "timeout_s")) {
            if (!mark_field(&seen, 1ull << 13u, cursor, key) ||
                !cursor.parse_number(&output->timeout_s, key)) return false;
        } else if (text_equal(key, "transport")) {
            if (!mark_field(&seen, 1ull << 14u, cursor, key) ||
                !cursor.parse_string(output->transport,
                    sizeof(output->transport), key)) return false;
        } else {
            cursor.error(key, "unknown board-event binding field",
                         FlightPackageSemanticStatus::UnknownField);
            return false;
        }
        first = false;
    }
    constexpr std::uint64_t kRequired = (1ull << 15u) - 1ull;
    if (!cursor.take('}', field) ||
        !finish_fields(seen, kRequired, cursor, field)) return false;
    if (output->event_id[0] == '\0' ||
        output->board_endpoint_id[0] == '\0' ||
        output->driver_id[0] == '\0' ||
        output->transport[0] == '\0' ||
        output->predicate_count == 0U ||
        output->timeout_s <= 0.0 ||
        output->timeout_s > 600.0 ||
        output->max_attempts == 0U ||
        output->max_attempts > 3U) {
        cursor.error(field, "board-event binding is outside its contract",
                     FlightPackageSemanticStatus::InvalidValue);
        return false;
    }
    for (std::size_t i = 0U; i < event_index; ++i) {
        if (text_equal(event_ids[i], output->event_id)) {
            cursor.error(field, "duplicate event_id in board binding",
                         FlightPackageSemanticStatus::DuplicateField);
            return false;
        }
    }
    output->endpoint_index = static_cast<std::uint8_t>(event_index);
    std::strncpy(event_ids[event_index], output->event_id,
                 kBoardEventIdBytes - 1U);
    event_ids[event_index][kBoardEventIdBytes - 1U] = '\0';
    return true;
}

bool parse_board_event_bindings(
    JsonCursor& cursor,
    BoardEventRuntimePackage* output,
    const char* field) noexcept {
    if (!cursor.take('[', field)) return false;
    bool first = true;
    char event_ids[kMaxBoardEventBindings][kBoardEventIdBytes] = {};
    while (!cursor.peek(']')) {
        if (!first && !cursor.take(',', field)) return false;
        if (output->event_count >= kMaxBoardEventBindings) {
            cursor.error(field, "board-event bindings exceed fixed capacity",
                         FlightPackageSemanticStatus::BoundsExceeded);
            return false;
        }
        if (!parse_board_event_binding(cursor,
                &output->events[output->event_count], event_ids,
                output->event_count, field)) return false;
        ++output->event_count;
        first = false;
    }
    return cursor.take(']', field);
}

bool expectation_matches(const char* actual, const char* expected) noexcept {
    return expected == nullptr || expected[0] == '\0' ||
           text_equal(actual, expected);
}

}  // namespace

const char* flight_package_semantic_status_name(
    FlightPackageSemanticStatus status) noexcept {
    switch (status) {
        case FlightPackageSemanticStatus::Ok: return "ok";
        case FlightPackageSemanticStatus::NullArgument: return "null_argument";
        case FlightPackageSemanticStatus::WrongPackageKind: return "wrong_package_kind";
        case FlightPackageSemanticStatus::InvalidJson: return "invalid_json";
        case FlightPackageSemanticStatus::MissingField: return "missing_field";
        case FlightPackageSemanticStatus::DuplicateField: return "duplicate_field";
        case FlightPackageSemanticStatus::UnknownField: return "unknown_field";
        case FlightPackageSemanticStatus::BoundsExceeded: return "bounds_exceeded";
        case FlightPackageSemanticStatus::SchemaMismatch: return "schema_mismatch";
        case FlightPackageSemanticStatus::InvalidValue: return "invalid_value";
        case FlightPackageSemanticStatus::AuthorityBindingMismatch:
            return "authority_binding_mismatch";
        case FlightPackageSemanticStatus::ContainedSchema:
            return "contained_schema";
    }
    return "unknown";
}

FlightPackageSemanticStatus decode_flight_gnc_package(
    const FlightPackageWireView& view,
    FlightGncRuntimePackage* output,
    FlightPackageSemanticReport* report) noexcept {
    FlightPackageSemanticReport local_report{};
    if (report == nullptr) report = &local_report;
    if (output == nullptr || view.payload == nullptr) {
        return set_report(report, FlightPackageSemanticStatus::NullArgument,
                          "", "required argument is null", 0u);
    }
    if (view.kind != FlightPackageWireKind::FlightGnc) {
        return set_report(report, FlightPackageSemanticStatus::WrongPackageKind,
                          "", "expected FlightGnc package", 0u);
    }
    *output = {};
    *report = {FlightPackageSemanticStatus::Ok, "", "", 0u};
    JsonCursor cursor(view.payload, view.payload_size, report);
    if (!cursor.take('{', "flight_gnc")) return report->status;
    std::uint64_t seen = 0u;
    bool first = true;
    char schema[48] = {};
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', "flight_gnc")) return report->status;
        char key[64] = {};
        if (!cursor.parse_string(key, sizeof(key), "flight_gnc") ||
            !cursor.take(':', key)) return report->status;
        std::uint64_t bit = 0u;
        if (text_equal(key, "allocation_id")) {
            bit = 1ull << 0u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !cursor.parse_string(output->allocation_id,
                    sizeof(output->allocation_id), key)) return report->status;
        } else if (text_equal(key, "compiler_version")) {
            bit = 1ull << 1u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !cursor.parse_string(output->compiler_version,
                    sizeof(output->compiler_version), key)) return report->status;
        } else if (text_equal(key, "control_id")) {
            bit = 1ull << 2u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !cursor.parse_string(output->control_id,
                    sizeof(output->control_id), key)) return report->status;
        } else if (text_equal(key, "created_at")) {
            bit = 1ull << 3u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !cursor.parse_string(output->created_at,
                    sizeof(output->created_at), key)) return report->status;
        } else if (text_equal(key, "derived_runtime_models")) {
            bit = 1ull << 4u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !parse_derived_models(cursor, output, key)) return report->status;
        } else if (text_equal(key, "execution_topology")) {
            bit = 1ull << 5u;
            char topology[24] = {};
            if (!mark_field(&seen, bit, cursor, key) ||
                !cursor.parse_string(topology, sizeof(topology), key)) return report->status;
            if (text_equal(topology, "fused-reserve")) {
                output->fused_reserve_topology = true;
            } else if (!text_equal(topology, "separated")) {
                return set_report(report, FlightPackageSemanticStatus::InvalidValue,
                                  key, "unknown GNC execution topology",
                                  cursor.offset());
            }
        } else if (text_equal(key, "gnc_design_hash")) {
            bit = 1ull << 6u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !cursor.parse_string(output->gnc_design_hash,
                    sizeof(output->gnc_design_hash), key)) return report->status;
        } else if (text_equal(key, "guidance_program")) {
            bit = 1ull << 7u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !parse_guidance_program(cursor, output, key)) return report->status;
        } else if (text_equal(key, "gain_schedule_artifact")) {
            bit = 1ull << 16u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !parse_gain_schedule_artifact(
                    cursor, &output->gain_schedule_artifact, key)) {
                return report->status;
            }
        } else if (text_equal(key, "navigation_id")) {
            bit = 1ull << 8u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !cursor.parse_string(output->navigation_id,
                    sizeof(output->navigation_id), key)) return report->status;
        } else if (text_equal(key, "package_id")) {
            bit = 1ull << 9u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !cursor.parse_string(output->package_id,
                    sizeof(output->package_id), key)) return report->status;
        } else if (text_equal(key, "qualified_envelope")) {
            bit = 1ull << 10u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !parse_qualified_envelope(cursor, &output->qualified_envelope,
                    key)) return report->status;
        } else if (text_equal(key, "runtime_parameters")) {
            bit = 1ull << 11u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !parse_runtime_parameters(cursor, output, key)) return report->status;
        } else if (text_equal(key, "scheduler_rates")) {
            bit = 1ull << 12u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !parse_scheduler_rates(cursor, &output->scheduler_rates,
                    key)) return report->status;
        } else if (text_equal(key, "schema_version")) {
            bit = 1ull << 13u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !cursor.parse_string(schema, sizeof(schema), key)) return report->status;
        } else if (text_equal(key, "seeker")) {
            bit = 1ull << 14u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !parse_seeker(cursor, &output->seeker, key)) return report->status;
        } else if (text_equal(key, "sensor_acceptance_matrix")) {
            bit = 1ull << 15u;
            if (!mark_field(&seen, bit, cursor, key) ||
                !parse_sensor_matrix(cursor, output, key)) return report->status;
        } else {
            cursor.error(key, "unknown FlightGnc field",
                         FlightPackageSemanticStatus::UnknownField);
            return report->status;
        }
        first = false;
    }
    constexpr std::uint64_t kAllFields = (1ull << 17u) - 1ull;
    constexpr std::uint64_t kRequiredFields =
        kAllFields & ~((1ull << 14u) | (1ull << 16u));
        // Seeker and scheduled-gain binding are omitted when unused.
    if (!cursor.take('}', "flight_gnc") || !cursor.finished() ||
        !finish_fields(seen, kRequiredFields, cursor, "flight_gnc")) {
        if (!cursor.finished() &&
            report->status == FlightPackageSemanticStatus::Ok) {
            cursor.error("flight_gnc", "trailing JSON bytes");
        }
        return report->status;
    }
    if (!text_equal(schema, "m13.flight-gnc-package.v1")) {
        return set_report(report, FlightPackageSemanticStatus::SchemaMismatch,
                          "schema_version", "unsupported GNC schema",
                          cursor.offset());
    }
    if (!valid_hash(output->gnc_design_hash) ||
        output->package_id[0] == '\0' || output->compiler_version[0] == '\0' ||
        output->navigation_id[0] == '\0' || output->control_id[0] == '\0' ||
        output->allocation_id[0] == '\0' ||
        output->guidance_segment_count == 0u) {
        return set_report(report, FlightPackageSemanticStatus::InvalidValue,
                          "flight_gnc", "GNC semantics are incomplete",
                          cursor.offset());
    }
    if (output->seeker.present &&
        (output->seeker.fov_half_angle_rad <= 0.0 ||
         output->seeker.fov_half_angle_rad > 3.14159265358979323846 ||
         output->seeker.boresight_az_rad < -3.14159265358979323846 ||
         output->seeker.boresight_az_rad > 3.14159265358979323846 ||
         output->seeker.boresight_el_rad < -1.57079632679489661923 ||
         output->seeker.boresight_el_rad > 1.57079632679489661923 ||
         output->seeker.min_range_m < 0.0 ||
         output->seeker.max_range_m <= output->seeker.min_range_m)) {
        return set_report(report, FlightPackageSemanticStatus::InvalidValue,
                          "seeker", "seeker geometry is outside bounds",
                          cursor.offset());
    }
    return set_report(report, FlightPackageSemanticStatus::Ok, "", "",
                      cursor.offset());
}

FlightPackageSemanticStatus decode_board_event_binding_package(
    const FlightPackageWireView& view,
    const BoardEventBindingDecodeExpectations& expectations,
    BoardEventRuntimePackage* output,
    BoardEventBindingPins* pins,
    FlightPackageSemanticReport* report) noexcept {
    FlightPackageSemanticReport local_report{};
    if (report == nullptr) report = &local_report;
    if (output == nullptr || pins == nullptr || view.payload == nullptr) {
        return set_report(report, FlightPackageSemanticStatus::NullArgument,
                          "", "required argument is null", 0u);
    }
    if (view.kind != FlightPackageWireKind::BoardEventBinding) {
        return set_report(report, FlightPackageSemanticStatus::WrongPackageKind,
                          "", "expected BoardEventBinding package", 0u);
    }
    *output = {};
    *pins = {};
    *report = {FlightPackageSemanticStatus::Ok, "", "", 0u};

    JsonCursor cursor(view.payload, view.payload_size, report);
    if (!cursor.take('{', "board_event_binding")) return report->status;
    std::uint64_t seen = 0u;
    bool first = true;
    char schema[48] = {};
    char source_plan_schema[48] = {};
    char created_at[kSemanticTimestampBytes] = {};
    char board_component_id[96] = {};
    char board_profile[24] = {};
    while (!cursor.peek('}')) {
        if (!first && !cursor.take(',', "board_event_binding")) {
            return report->status;
        }
        char key[64] = {};
        if (!cursor.parse_string(key, sizeof(key), "board_event_binding") ||
            !cursor.take(':', key)) return report->status;
        if (text_equal(key, "board_component_id")) {
            if (!mark_field(&seen, 1ull << 0u, cursor, key) ||
                !cursor.parse_string(board_component_id,
                    sizeof(board_component_id), key)) return report->status;
        } else if (text_equal(key, "board_profile")) {
            if (!mark_field(&seen, 1ull << 1u, cursor, key) ||
                !cursor.parse_string(board_profile, sizeof(board_profile), key)) {
                return report->status;
            }
        } else if (text_equal(key, "created_at")) {
            if (!mark_field(&seen, 1ull << 2u, cursor, key) ||
                !cursor.parse_string(created_at, sizeof(created_at), key)) {
                return report->status;
            }
        } else if (text_equal(key, "event_bindings")) {
            if (!mark_field(&seen, 1ull << 3u, cursor, key) ||
                !parse_board_event_bindings(cursor, output, key)) {
                return report->status;
            }
        } else if (text_equal(key, "firmware_sha256")) {
            if (!mark_field(&seen, 1ull << 4u, cursor, key) ||
                !cursor.parse_string(pins->firmware_sha256,
                    sizeof(pins->firmware_sha256), key)) return report->status;
        } else if (text_equal(key, "flight_event_plan_hash")) {
            if (!mark_field(&seen, 1ull << 5u, cursor, key) ||
                !cursor.parse_string(pins->flight_event_plan_hash,
                    sizeof(pins->flight_event_plan_hash), key)) return report->status;
        } else if (text_equal(key, "flight_event_plan_id")) {
            if (!mark_field(&seen, 1ull << 6u, cursor, key) ||
                !cursor.parse_string(pins->flight_event_plan_id,
                    sizeof(pins->flight_event_plan_id), key)) return report->status;
        } else if (text_equal(key, "flight_event_plan_schema")) {
            if (!mark_field(&seen, 1ull << 7u, cursor, key) ||
                !cursor.parse_string(source_plan_schema,
                    sizeof(source_plan_schema), key)) return report->status;
        } else if (text_equal(key, "flight_gnc_package_hash")) {
            if (!mark_field(&seen, 1ull << 8u, cursor, key) ||
                !cursor.parse_string(pins->flight_gnc_package_hash,
                    sizeof(pins->flight_gnc_package_hash), key)) {
                return report->status;
            }
        } else if (text_equal(key, "flight_gnc_package_id")) {
            if (!mark_field(&seen, 1ull << 9u, cursor, key) ||
                !cursor.parse_string(pins->flight_gnc_package_id,
                    sizeof(pins->flight_gnc_package_id), key)) return report->status;
        } else if (text_equal(key, "hardware_configuration_hash")) {
            if (!mark_field(&seen, 1ull << 10u, cursor, key) ||
                !cursor.parse_string(pins->hardware_configuration_hash,
                    sizeof(pins->hardware_configuration_hash), key)) {
                return report->status;
            }
        } else if (text_equal(key, "hardware_configuration_id")) {
            if (!mark_field(&seen, 1ull << 11u, cursor, key) ||
                !cursor.parse_string(pins->hardware_configuration_id,
                    sizeof(pins->hardware_configuration_id), key)) {
                return report->status;
            }
        } else if (text_equal(key, "package_id")) {
            if (!mark_field(&seen, 1ull << 12u, cursor, key) ||
                !cursor.parse_string(pins->package_id,
                    sizeof(pins->package_id), key)) return report->status;
        } else if (text_equal(key, "schema_version")) {
            if (!mark_field(&seen, 1ull << 13u, cursor, key) ||
                !cursor.parse_string(schema, sizeof(schema), key)) {
                return report->status;
            }
        } else {
            cursor.error(key, "unknown BoardEventBinding field",
                         FlightPackageSemanticStatus::UnknownField);
            return report->status;
        }
        first = false;
    }
    constexpr std::uint64_t kRequired = (1ull << 14u) - 1ull;
    if (!cursor.take('}', "board_event_binding") || !cursor.finished() ||
        !finish_fields(seen, kRequired, cursor, "board_event_binding")) {
        if (!cursor.finished() &&
            report->status == FlightPackageSemanticStatus::Ok) {
            cursor.error("board_event_binding", "trailing JSON bytes");
        }
        return report->status;
    }
    if (!text_equal(schema, "m13.board-event-binding-package.v1") ||
        !text_equal(source_plan_schema, "m13.flight-event-plan.v1")) {
        return set_report(report, FlightPackageSemanticStatus::SchemaMismatch,
                          "schema_version", "unsupported board-event schema",
                          cursor.offset());
    }
    if (!valid_hash(pins->flight_event_plan_hash) ||
        !valid_hash(pins->flight_gnc_package_hash) ||
        !valid_hash(pins->hardware_configuration_hash) ||
        !valid_hash(pins->firmware_sha256) ||
        pins->package_id[0] == '\0' ||
        pins->flight_event_plan_id[0] == '\0' ||
        pins->flight_gnc_package_id[0] == '\0' ||
        pins->hardware_configuration_id[0] == '\0' ||
        output->event_count == 0U ||
        !(text_equal(board_profile, "mcu") ||
          text_equal(board_profile, "linux") ||
          text_equal(board_profile, "accelerated")) ||
        board_component_id[0] == '\0') {
        return set_report(report, FlightPackageSemanticStatus::InvalidValue,
                          "board_event_binding",
                          "board-event binding semantics are incomplete",
                          cursor.offset());
    }
    if (!expectation_matches(pins->flight_gnc_package_id,
            expectations.flight_gnc_package_id) ||
        !expectation_matches(pins->flight_gnc_package_hash,
            expectations.flight_gnc_package_hash) ||
        !expectation_matches(pins->hardware_configuration_id,
            expectations.hardware_configuration_id) ||
        !expectation_matches(pins->hardware_configuration_hash,
            expectations.hardware_configuration_hash) ||
        !expectation_matches(pins->firmware_sha256,
            expectations.firmware_sha256)) {
        return set_report(report,
                          FlightPackageSemanticStatus::AuthorityBindingMismatch,
                          "board_event_binding",
                          "board-event binding pins do not match release inputs",
                          cursor.offset());
    }
    output->present = true;
    return set_report(report, FlightPackageSemanticStatus::Ok, "", "",
                      cursor.offset());
}

FlightPackageSemanticStatus decode_flight_execution_package(
    const FlightPackageWireView& view,
    FlightPackageSemanticReport* report) noexcept {
    FlightPackageSemanticReport local_report{};
    if (report == nullptr) report = &local_report;
    if (view.payload == nullptr) {
        return set_report(report, FlightPackageSemanticStatus::NullArgument,
                          "", "required argument is null", 0u);
    }
    if (view.kind != FlightPackageWireKind::FlightExecution) {
        return set_report(report, FlightPackageSemanticStatus::WrongPackageKind,
                          "", "expected FlightExecution package", 0u);
    }
    if (!contains_flight_execution_v2_marker(view.payload, view.payload_size)) {
        return set_report(report, FlightPackageSemanticStatus::SchemaMismatch,
                          "schema_version", "unsupported execution schema",
                          view.payload_size);
    }
    // No v2 body field is parsed or copied. The signed envelope can be
    // recognized for an explicit containment diagnostic, but never becomes a
    // runtime object or board authority.
    return set_report(
        report, FlightPackageSemanticStatus::ContainedSchema,
        "schema_version", "flight_execution_v2_contained", view.payload_size);
}

}  // namespace jihad::runtime
