// The address field: an address counts only when it is picked from the suggestions.
import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react-native";
import { AddressAutocomplete, type PickedAddress } from "../components/AddressAutocomplete";

const HINT = "יש לבחור כתובת מתוך ההצעות שמופיעות בזמן ההקלדה";

// Photon answer with one address, or none
function photon(features: object[]) {
  return Promise.resolve({ json: () => Promise.resolve({ features }) });
}
const DIZENGOFF = {
  geometry: { coordinates: [34.7745, 32.0809] },
  properties: { street: "דיזנגוף", housenumber: "50", city: "תל אביב" },
};

// Like the create screens: typing clears the pick, picking a suggestion sets it
function Form({ onPick }: { onPick: (a: PickedAddress) => void }) {
  const [text, setText] = React.useState("");
  const [picked, setPicked] = React.useState(false);
  return (
    <AddressAutocomplete
      value={text}
      placeholder="כתובת"
      picked={picked}
      onChangeText={(t) => {
        setText(t);
        setPicked(false);
      }}
      onPick={(a) => {
        setPicked(true);
        onPick(a);
      }}
    />
  );
}

afterEach(() => {
  (global as any).fetch = undefined;
});

describe("AddressAutocomplete", () => {
  test("shows the hint for typed text that was not picked", async () => {
    await render(<AddressAutocomplete value="רחוב כלשהו" onChangeText={() => {}} onPick={() => {}} />);
    expect(screen.getByText(HINT)).toBeTruthy();
  });

  test("no hint when the address was picked or the field is empty", async () => {
    await render(<AddressAutocomplete value="דיזנגוף 50" picked onChangeText={() => {}} onPick={() => {}} />);
    expect(screen.queryByText(HINT)).toBeNull();
    await render(<AddressAutocomplete value="" onChangeText={() => {}} onPick={() => {}} />);
    expect(screen.queryByText(HINT)).toBeNull();
  });

  test("picking a suggestion gives its coordinates and clears the hint", async () => {
    (global as any).fetch = jest.fn(() => photon([DIZENGOFF]));
    const onPick = jest.fn();
    await render(<Form onPick={onPick} />);

    await fireEvent.changeText(screen.getByPlaceholderText("כתובת"), "דיזנגוף 50");
    expect(screen.queryByText(HINT)).toBeNull(); // still waiting for suggestions

    const item = await waitFor(() => screen.getByText("📍 דיזנגוף 50, תל אביב"));
    await fireEvent.press(item);
    expect(onPick).toHaveBeenCalledWith({ label: "דיזנגוף 50, תל אביב", lat: 32.0809, lon: 34.7745 });
    expect(screen.queryByText(HINT)).toBeNull();
  });

  test("shows the hint when the typed text has no suggestions", async () => {
    (global as any).fetch = jest.fn(() => photon([]));
    await render(<Form onPick={() => {}} />);
    await fireEvent.changeText(screen.getByPlaceholderText("כתובת"), "אין כזאת כתובת");
    await waitFor(() => expect(screen.getByText(HINT)).toBeTruthy());
  });
});
