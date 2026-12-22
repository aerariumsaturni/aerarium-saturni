import BankReturn from "@/components/settings/BankReturn";

// Where the bank sends the browser after the approval (control/banks_api.py: CALLBACK).
export default function BankReturnPage() {
  return <BankReturn />;
}
