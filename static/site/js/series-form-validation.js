/* ==========================================================================
   Series year validation
   Checks "Year Began" / "Year Ended" as they change, and blocks Save with an
   alert at the top of the form while either is still invalid. The server
   (comicsdb/forms/series.py) runs the same checks.
   Inputs are found by the data-year-began / data-year-end attributes that
   SeriesForm sets, so this does nothing on other forms.
   It also blanks and disables "Year Ended" while the "Series type" is one
   listed in the select's data-no-year-end-types attribute (One-Shot, Annual).
   ========================================================================== */
(function () {
    'use strict';

    var MINIMUM_YEAR = 1900;

    function parseYear(input) {
        var value = input.value.trim();
        if (value === '') {
            return null;
        }
        var year = Number(value);
        return Number.isInteger(year) ? year : null;
    }

    function fieldLabel(input) {
        var label = document.querySelector('label[for="' + input.id + '"]');
        return label ? label.textContent.trim() : input.name;
    }

    // Returns the error message for an input, or '' when it is valid.
    function yearError(input, began) {
        var year = parseYear(input);
        if (year === null) {
            return '';
        }
        if (year <= MINIMUM_YEAR) {
            return input.dataset.yearMinError;
        }
        if (input.dataset.yearOrderError !== undefined && began) {
            var beganYear = parseYear(began);
            if (beganYear !== null && year < beganYear) {
                return input.dataset.yearOrderError;
            }
        }
        return '';
    }

    function showFieldError(input, message) {
        var control = input.closest('.control');
        control.querySelectorAll('.help.is-danger').forEach(function (el) {
            // Drop our previous message, and the server's copy of the one we're about to show.
            if (el.dataset.yearError !== undefined || el.textContent.trim() === message) {
                el.remove();
            }
        });
        input.classList.toggle('is-danger', Boolean(message));
        if (message) {
            var help = document.createElement('p');
            help.className = 'help is-danger';
            help.dataset.yearError = '';
            help.textContent = message;
            input.insertAdjacentElement('afterend', help);
        }
    }

    function init() {
        var began = document.querySelector('input[data-year-began]');
        var ended = document.querySelector('input[data-year-end]');
        if (!began || !ended) {
            return;
        }
        var form = began.form;
        var section = began.closest('.box');
        var alertBox = null;

        function validate() {
            var errors = [];
            [began, ended].forEach(function (input) {
                var message = yearError(input, began);
                showFieldError(input, message);
                if (message) {
                    errors.push({ input: input, message: message });
                }
            });
            if (!errors.length && alertBox) {
                alertBox.remove();
                alertBox = null;
            }
            return errors;
        }

        function showAlert(errors) {
            if (alertBox) {
                alertBox.remove();
            }
            alertBox = document.createElement('div');
            alertBox.setAttribute('role', 'alert');
            errors.forEach(function (error) {
                // Same markup as comicsdb/partials/form_errors.html
                var note = document.createElement('div');
                note.className = 'notification is-danger is-light';
                var close = document.createElement('button');
                close.type = 'button';
                close.className = 'delete';
                close.setAttribute('aria-label', 'close');
                close.addEventListener('click', function () { note.remove(); });
                var label = document.createElement('strong');
                label.textContent = fieldLabel(error.input) + ':';
                note.append(close, label, ' ' + error.message);
                alertBox.appendChild(note);
            });
            var heading = section.querySelector('h2');
            heading.insertAdjacentElement('afterend', alertBox);
            section.scrollIntoView({ block: 'start' });
        }

        function onChange(event) {
            // A new value makes any error the server rendered for this field stale.
            event.target.closest('.control')
                .querySelectorAll('.help.is-danger:not([data-year-error])')
                .forEach(function (el) { el.remove(); });
            validate();
        }

        began.addEventListener('change', onChange);
        ended.addEventListener('change', onChange);

        var seriesType = document.querySelector('select[data-no-year-end-types]');
        if (seriesType) {
            var noYearEndTypes = seriesType.dataset.noYearEndTypes.split(',');
            var savedYearEnd = '';

            var syncYearEnd = function () {
                var disable = noYearEndTypes.indexOf(seriesType.value) !== -1;
                if (disable && !ended.disabled) {
                    // Keep the value so it comes back if another type is picked.
                    savedYearEnd = ended.value;
                    ended.value = '';
                    ended.closest('.control')
                        .querySelectorAll('.help.is-danger')
                        .forEach(function (el) { el.remove(); });
                } else if (!disable && ended.disabled) {
                    ended.value = savedYearEnd;
                }
                ended.disabled = disable;
                validate();
            };

            seriesType.addEventListener('change', syncYearEnd);
            syncYearEnd();
        }

        form.addEventListener('submit', function (event) {
            var errors = validate();
            if (errors.length) {
                event.preventDefault();
                showAlert(errors);
                errors[0].input.focus({ preventScroll: true });
            }
        });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
